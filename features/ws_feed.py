"""
ws_feed.py
==========
WebSocket price feed with reconnect backoff + health tracking.

Production: replace `_open_socket` / `_read_loop` with the real Dhan market-feed
socket. The supervisor (backoff, resubscribe, health) stays the same.

Offline/tests: this stub stays "connected" until `simulate_disconnect()` is
called, then reconnects with exponential backoff + jitter.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from typing import Callable, Dict, Optional, Set

log = logging.getLogger("ws_feed")


class WSPriceFeed:
    """LTP cache + reconnect supervisor."""

    def __init__(
        self,
        client_id: str,
        access_token: str,
        on_tick: Optional[Callable[[str, float], None]] = None,
        *,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        stale_after: float = 20.0,
        on_status: Optional[Callable[[str], None]] = None,
    ):
        self.client_id = client_id
        self.access_token = access_token
        self.on_tick = on_tick
        self.on_status = on_status  # "connected" | "disconnected" | "reconnecting"

        self.base_delay = float(base_delay)
        self.max_delay = float(max_delay)
        self.stale_after = float(stale_after)

        self._ltp: Dict[str, float] = {}
        self._spot: Dict[str, float] = {}
        self._subs: Set[str] = set()
        self._spot_syms: Set[str] = set()

        self._running = False
        self._connected = False
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._fail_count = 0
        self._last_tick_ts = 0.0
        self._last_connect_ts = 0.0
        self._last_disconnect_ts = 0.0
        self._force_disconnect = False
        self._connect_impl = self._default_connect_impl

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._supervisor, name="ws-feed-supervisor", daemon=True
        )
        self._thread.start()
        log.info(
            "WSPriceFeed supervisor started (base=%.1fs max=%.1fs stale=%.1fs)",
            self.base_delay,
            self.max_delay,
            self.stale_after,
        )

    def stop(self) -> None:
        self._running = False
        self._force_disconnect = True
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        with self._lock:
            self._connected = False
        self._emit_status("disconnected")

    def subscribe(self, sec_id) -> None:
        sid = str(sec_id)
        with self._lock:
            self._subs.add(sid)
        log.debug("WS subscribe %s (connected=%s)", sid, self._connected)

    def unsubscribe(self, sec_id) -> None:
        sid = str(sec_id)
        with self._lock:
            self._subs.discard(sid)

    def watch_spot(self, symbol: str) -> None:
        """Track which index symbol maps to spot cache (for health/get_spot)."""
        with self._lock:
            self._spot_syms.add(symbol.upper())

    def get_ltp(self, sec_id) -> Optional[float]:
        return self._ltp.get(str(sec_id))

    def get_spot(self, symbol: str) -> Optional[float]:
        return self._spot.get(symbol.upper())

    def is_connected(self) -> bool:
        with self._lock:
            return self._connected and self._running

    def seconds_since_tick(self) -> float:
        if self._last_tick_ts <= 0:
            return float("inf")
        return time.time() - self._last_tick_ts

    def is_healthy(self, require_recent_tick: bool = True) -> bool:
        """
        Healthy = connected, and (optionally) a tick arrived within stale_after.
        During reconnect gaps this returns False so the engine can poll REST.
        """
        if not self.is_connected():
            return False
        if not require_recent_tick:
            return True
        # Freshly connected with no tick yet: allow a short grace window
        if self._last_tick_ts <= 0:
            return (time.time() - self._last_connect_ts) < self.stale_after
        return self.seconds_since_tick() <= self.stale_after

    def backoff_delay(self, fail_count: Optional[int] = None) -> float:
        """Exponential backoff with full jitter: delay in [0, min(max, base*2^n)]."""
        n = self._fail_count if fail_count is None else fail_count
        cap = min(self.max_delay, self.base_delay * (2 ** max(0, n)))
        return random.uniform(0.0, cap)

    # ----------------------------------------------------------- test hooks
    def simulate_disconnect(self) -> None:
        """Force a disconnect so the supervisor reconnects with backoff."""
        self._force_disconnect = True
        self._wake.set()
        log.warning("WS simulate_disconnect requested")

    def inject_tick(self, sid: str, price: float, symbol: Optional[str] = None) -> None:
        """Push a tick into the cache (tests / offline)."""
        sid = str(sid)
        with self._lock:
            self._ltp[sid] = float(price)
            if symbol:
                self._spot[symbol.upper()] = float(price)
            self._last_tick_ts = time.time()
        if self._running and self.on_tick and self.is_connected():
            self.on_tick(sid, float(price))

    # ------------------------------------------------------- supervisor
    def _emit_status(self, status: str) -> None:
        if self.on_status:
            try:
                self.on_status(status)
            except Exception as e:  # pragma: no cover
                log.debug("on_status error: %s", e)

    def _set_connected(self, value: bool) -> None:
        with self._lock:
            was = self._connected
            self._connected = value
        if value and not was:
            self._last_connect_ts = time.time()
            self._emit_status("connected")
        elif not value and was:
            self._last_disconnect_ts = time.time()
            self._emit_status("disconnected")

    def _default_connect_impl(self) -> None:
        """
        Stub connection: mark connected and wait until stop/disconnect.
        Real Dhan WS should block here reading frames and calling inject_tick /
        _on_frame handlers until the socket dies.
        """
        self._force_disconnect = False
        self._set_connected(True)
        self._resubscribe()
        log.info("WS connected (stub)")
        while self._running and not self._force_disconnect:
            # Idle wait — real impl would read socket with timeout
            if self._wake.wait(timeout=0.5):
                self._wake.clear()
                if self._force_disconnect or not self._running:
                    break
        self._set_connected(False)
        if self._force_disconnect and self._running:
            raise ConnectionError("websocket disconnected")

    def _resubscribe(self) -> None:
        with self._lock:
            subs = list(self._subs)
        if subs:
            log.info("WS resubscribe %d instruments after connect", len(subs))
        # Real impl would send subscribe frames here for each sid

    def _supervisor(self) -> None:
        while self._running:
            try:
                self._connect_impl()
                # Clean exit (stop) — no backoff
                if not self._running:
                    break
                # Unexpected return without raise — treat as drop
                raise ConnectionError("websocket session ended")
            except Exception as e:
                self._set_connected(False)
                if not self._running:
                    break
                self._fail_count += 1
                delay = self.backoff_delay()
                log.warning(
                    "WS disconnected (%s) — reconnect #%d in %.2fs",
                    e,
                    self._fail_count,
                    delay,
                )
                self._emit_status("reconnecting")
                # Sleep in slices so stop() can interrupt quickly
                end = time.time() + delay
                while self._running and time.time() < end:
                    remaining = end - time.time()
                    if self._wake.wait(timeout=min(0.5, max(0.05, remaining))):
                        self._wake.clear()
                        if not self._running:
                            break
                continue
            # Successful session that ended via stop already handled
        self._set_connected(False)
        log.info("WS supervisor stopped (fails=%d)", self._fail_count)

    def mark_session_ok(self) -> None:
        """Call after a healthy session/tick stretch to reset backoff."""
        if self._fail_count:
            log.info("WS health restored — reset backoff (was fail #%d)", self._fail_count)
        self._fail_count = 0
