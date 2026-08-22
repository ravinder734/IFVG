"""
Bar-by-bar replay of IFVG + Body Break on historical spot candles.

Assumptions (deliberately conservative):
  - Same-bar SL + target → stop wins (adverse fill).
  - Target / SL fills at the level, not the wick extreme.
  - Round-trip cost deducted in index points.
  - ATM option P&L is approximated as 0.5 * spot move * lot_size (delta 0.5).
    Index-points P&L is the primary research metric.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DRAGON = os.path.join(ROOT, "ml", "dragon")
for p in (ROOT, DRAGON):
    if p not in sys.path:
        sys.path.insert(0, p)

import dragon_ifvg_strategy as S  # noqa: E402
from ifvg_target import resolve_target  # noqa: E402


def _prev_day_hilo(candles: List[dict], as_of: dt.date) -> Tuple[Optional[float], Optional[float]]:
    days: Dict[dt.date, Tuple[float, float]] = {}
    for c in candles:
        d = c["time"].date()
        if d >= as_of:
            continue
        cur = days.get(d)
        if cur is None:
            days[d] = (c["high"], c["low"])
        else:
            days[d] = (max(cur[0], c["high"]), min(cur[1], c["low"]))
    if not days:
        return None, None
    last = max(days.keys())
    return days[last][0], days[last][1]


def _session_start_idx(candles: List[dict], i: int) -> int:
    day = candles[i]["time"].date()
    for j in range(i, -1, -1):
        if candles[j]["time"].date() != day:
            return j + 1
    return 0


@dataclass
class BacktestConfig:
    symbol: str = "BANKNIFTY"
    min_rr: float = 1.5
    min_target_pts: float = 25.0
    min_gap_pts: float = 12.0
    last_entry: dt.time = dt.time(14, 30)
    first_entry: dt.time = dt.time(9, 45)
    force_exit: dt.time = dt.time(15, 20)
    warmup: int = 20
    fwd_scan: int = 20
    min_c2_body_pts: float = 15.0
    cost_pts: float = 12.0
    lots: int = 1
    lot_size: int = 30
    max_trades_per_day: int = 2
    max_daily_loss_pts: float = 80.0
    option_delta: float = 0.5


@dataclass
class TradeResult:
    symbol: str
    side: str
    entry_time: str
    exit_time: str
    entry: float
    exit: float
    sl: float
    target: Optional[float]
    target_src: Optional[str]
    reason: str
    pts: float
    pts_net: float
    rupees_index: float
    rupees_option_approx: float


@dataclass
class BacktestResult:
    config: BacktestConfig
    trades: List[TradeResult] = field(default_factory=list)
    skipped_no_target: int = 0
    skipped_tiny_gap: int = 0

    @property
    def net_pts(self) -> float:
        return sum(t.pts_net for t in self.trades)

    @property
    def gross_pts(self) -> float:
        return sum(t.pts for t in self.trades)


def _gap_size(sig: dict) -> float:
    return abs(float(sig["ifvg_high"]) - float(sig["ifvg_low"]))


def run_backtest(candles: List[dict], cfg: BacktestConfig) -> BacktestResult:
    prev_fwd = S.IFVG_FWD_SCAN
    S.IFVG_FWD_SCAN = cfg.fwd_scan
    try:
        return _run(candles, cfg)
    finally:
        S.IFVG_FWD_SCAN = prev_fwd


def _run(candles: List[dict], cfg: BacktestConfig) -> BacktestResult:
    result = BacktestResult(config=cfg)
    if not candles:
        return result

    consumed = set()
    session_date = None
    daily_pts = 0.0
    daily_trades = 0
    open_trade = None  # dict

    for i, candle in enumerate(candles):
        day = candle["time"].date()
        tclock = candle["time"].time()
        if session_date != day:
            consumed = set()
            session_date = day
            daily_pts = 0.0
            daily_trades = 0

        if open_trade is not None:
            side = open_trade["side"]
            sl = open_trade["sl"]
            tgt = open_trade["target"]
            hit_sl = S.check_exit(side, candle, sl) is not None
            hit_tgt = False
            if tgt is not None:
                if side == "CE" and candle["high"] >= tgt:
                    hit_tgt = True
                if side == "PE" and candle["low"] <= tgt:
                    hit_tgt = True
            force = tclock >= cfg.force_exit
            reason = None
            exit_px = None
            if hit_sl and hit_tgt:
                reason, exit_px = "SL_SAME_BAR", sl
            elif hit_sl:
                reason, exit_px = "SL_MID_FVG_CANDLE", sl
            elif hit_tgt:
                reason, exit_px = f"TARGET_{open_trade.get('target_src') or 'STRUCT'}", tgt
            elif force:
                reason, exit_px = "FORCE_CLOSE_1520", candle["close"]

            if reason:
                entry = open_trade["entry"]
                pts = (exit_px - entry) if side == "CE" else (entry - exit_px)
                pts_net = pts - cfg.cost_pts
                qty = cfg.lots * cfg.lot_size
                tr = TradeResult(
                    symbol=cfg.symbol,
                    side=side,
                    entry_time=open_trade["entry_time"].isoformat(sep=" "),
                    exit_time=candle["time"].isoformat(sep=" "),
                    entry=entry,
                    exit=float(exit_px),
                    sl=sl,
                    target=tgt,
                    target_src=open_trade.get("target_src"),
                    reason=reason,
                    pts=pts,
                    pts_net=pts_net,
                    rupees_index=pts_net * qty,
                    rupees_option_approx=pts_net * cfg.option_delta * qty,
                )
                result.trades.append(tr)
                daily_pts += pts_net
                daily_trades += 1
                open_trade = None
            continue

        if i + 1 < cfg.warmup:
            continue
        if tclock > cfg.last_entry:
            continue
        if tclock < cfg.first_entry:
            continue
        if daily_trades >= cfg.max_trades_per_day:
            continue
        if daily_pts <= -abs(cfg.max_daily_loss_pts):
            continue

        window = candles[: i + 1]
        sess = _session_start_idx(candles, i)
        sig = S.detect_ifvg_signal(window, consumed_zones=consumed, session_start_idx=sess)
        if not sig:
            continue
        if _gap_size(sig) < cfg.min_gap_pts:
            result.skipped_tiny_gap += 1
            continue
        mid = window[sig["mid_idx"]]
        c2_body = abs(mid["close"] - mid["open"])
        if c2_body < cfg.min_c2_body_pts:
            result.skipped_tiny_gap += 1
            continue

        pdh, pdl = _prev_day_hilo(candles[: i + 1], day)
        tgt, src = resolve_target(
            window,
            sig["side"],
            sig["entry_spot"],
            pdh=pdh,
            pdl=pdl,
            min_dist=cfg.min_target_pts,
            lookback=80,
            sl_spot=sig["sl_spot"],
            min_rr=cfg.min_rr,
            strength=3,
        )
        if tgt is None:
            result.skipped_no_target += 1
            consumed.add(sig["zone_key"])
            continue

        consumed.add(sig["zone_key"])
        open_trade = {
            "side": sig["side"],
            "entry": float(sig["entry_spot"]),
            "sl": float(sig["sl_spot"]),
            "target": float(tgt),
            "target_src": src,
            "entry_time": candle["time"],
        }

    if open_trade is not None:
        last = candles[-1]
        entry = open_trade["entry"]
        side = open_trade["side"]
        exit_px = last["close"]
        pts = (exit_px - entry) if side == "CE" else (entry - exit_px)
        pts_net = pts - cfg.cost_pts
        qty = cfg.lots * cfg.lot_size
        result.trades.append(
            TradeResult(
                symbol=cfg.symbol,
                side=side,
                entry_time=open_trade["entry_time"].isoformat(sep=" "),
                exit_time=last["time"].isoformat(sep=" "),
                entry=entry,
                exit=float(exit_px),
                sl=open_trade["sl"],
                target=open_trade["target"],
                target_src=open_trade.get("target_src"),
                reason="EOD_FLAT",
                pts=pts,
                pts_net=pts_net,
                rupees_index=pts_net * qty,
                rupees_option_approx=pts_net * cfg.option_delta * qty,
            )
        )
    return result
