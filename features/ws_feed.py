"""
Minimal WebSocket price feed stub.

In production this wraps the Dhan market-feed WebSocket.
Here it provides the interface expected by IFVGEngine so the
strategy can run in paper / offline / unit-test mode.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Dict, Optional

log = logging.getLogger("ws_feed")


class WSPriceFeed:
    """In-memory LTP cache with optional tick callback."""

    def __init__(
        self,
        client_id: str,
        access_token: str,
        on_tick: Optional[Callable[[str, float], None]] = None,
    ):
        self.client_id = client_id
        self.access_token = access_token
        self.on_tick = on_tick
        self._ltp: Dict[str, float] = {}
        self._spot: Dict[str, float] = {}
        self._subs: set[str] = set()
        self._running = False
        self._lock = threading.Lock()

    def start(self) -> None:
        self._running = True
        log.info("WSPriceFeed started (stub/offline mode)")

    def stop(self) -> None:
        self._running = False

    def subscribe(self, sec_id) -> None:
        sid = str(sec_id)
        with self._lock:
            self._subs.add(sid)

    def unsubscribe(self, sec_id) -> None:
        sid = str(sec_id)
        with self._lock:
            self._subs.discard(sid)

    def get_ltp(self, sec_id) -> Optional[float]:
        return self._ltp.get(str(sec_id))

    def get_spot(self, symbol: str) -> Optional[float]:
        return self._spot.get(symbol.upper())

    def inject_tick(self, sid: str, price: float, symbol: Optional[str] = None) -> None:
        """Test / offline helper: push a tick into the cache and fire callback."""
        sid = str(sid)
        with self._lock:
            self._ltp[sid] = float(price)
            if symbol:
                self._spot[symbol.upper()] = float(price)
        if self._running and self.on_tick:
            self.on_tick(sid, float(price))
