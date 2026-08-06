"""
ifvg_target.py
==============
Structural target resolution for IFVG + Body Break trades.

Looks for the nearest level beyond entry among:
  OB (order block approx), FVG, BSL (swing highs), SSL (swing lows),
  PDH / PDL, GapFill.
"""
from __future__ import annotations

from typing import List, Optional, Tuple


def body_top(c: dict) -> float:
    return max(c["open"], c["close"])


def body_bot(c: dict) -> float:
    return min(c["open"], c["close"])


def find_fvgs(candles: List[dict]) -> List[dict]:
    fvgs = []
    n = len(candles)
    for i in range(n - 2):
        c1, c3 = candles[i], candles[i + 2]
        if c3["low"] > c1["high"]:
            fvgs.append(
                {
                    "idx": i + 1,
                    "type": "BullFVG",
                    "gap_low": c1["high"],
                    "gap_high": c3["low"],
                }
            )
        elif c3["high"] < c1["low"]:
            fvgs.append(
                {
                    "idx": i + 1,
                    "type": "BearFVG",
                    "gap_low": c3["high"],
                    "gap_high": c1["low"],
                }
            )
    return fvgs


def find_swing_pivots(
    candles: List[dict], lookback: int = 40, strength: int = 3
) -> Tuple[List[float], List[float]]:
    """Return swing highs / lows using a local-extremum of `strength` bars each side."""
    highs, lows = [], []
    n = len(candles)
    if n < strength * 2 + 1:
        return highs, lows
    start = max(0, n - lookback)
    for i in range(start + strength, n - strength):
        h = candles[i]["high"]
        l = candles[i]["low"]
        left = candles[i - strength : i]
        right = candles[i + 1 : i + 1 + strength]
        if all(h > c["high"] for c in left) and all(h >= c["high"] for c in right):
            highs.append(h)
        if all(l < c["low"] for c in left) and all(l <= c["low"] for c in right):
            lows.append(l)
    return highs, lows


def find_order_blocks(candles: List[dict], lookback: int = 40) -> Tuple[List[float], List[float]]:
    """
    Approximate OBs:
      Bullish OB → body bottom of last red candle before an impulsive green move
      Bearish OB → body top of last green candle before an impulsive red move
    Returns (bullish_ob_levels, bearish_ob_levels) as price levels for targets.
    """
    bull_obs, bear_obs = [], []
    n = len(candles)
    start = max(1, n - lookback)
    for i in range(start, n):
        c = candles[i]
        prev = candles[i - 1]
        # Impulsive green after red → bullish OB at prev body
        if c["close"] > c["open"] and prev["close"] < prev["open"]:
            if (c["close"] - c["open"]) > abs(prev["close"] - prev["open"]) * 0.8:
                bull_obs.append(body_bot(prev))
        # Impulsive red after green → bearish OB at prev body
        if c["close"] < c["open"] and prev["close"] > prev["open"]:
            if (prev["open"] - prev["close"]) > abs(c["close"] - c["open"]) * 0.8:
                bear_obs.append(body_top(prev))
    return bull_obs, bear_obs


def stop_loss_from_middle(mid_candle: dict, side: str) -> float:
    """SL at C2 (middle FVG candle) body: CE → body low, PE → body high."""
    if side == "CE":
        return min(mid_candle["open"], mid_candle["close"])
    return max(mid_candle["open"], mid_candle["close"])


def resolve_target(
    candles: List[dict],
    side: str,
    entry: float,
    pdh: Optional[float] = None,
    pdl: Optional[float] = None,
    min_dist: float = 0.0,
    lookback: int = 80,
) -> Tuple[Optional[float], Optional[str]]:
    """
    Nearest structural level beyond entry.
    CE → nearest level ABOVE entry; PE → nearest level BELOW entry.
    """
    candidates: List[Tuple[float, str]] = []

    swing_h, swing_l = find_swing_pivots(candles, lookback=lookback, strength=3)
    for h in swing_h:
        candidates.append((h, "BSL"))
    for l in swing_l:
        candidates.append((l, "SSL"))

    bull_ob, bear_ob = find_order_blocks(candles, lookback=lookback)
    for lvl in bull_ob:
        candidates.append((lvl, "OB"))
    for lvl in bear_ob:
        candidates.append((lvl, "OB"))

    for fvg in find_fvgs(candles[-lookback:] if lookback else candles):
        # Gap fill / opposite FVG edges as magnets
        candidates.append((fvg["gap_low"], "FVG"))
        candidates.append((fvg["gap_high"], "FVG"))
        mid = (fvg["gap_low"] + fvg["gap_high"]) / 2.0
        candidates.append((mid, "GapFill"))

    if pdh is not None:
        candidates.append((float(pdh), "PDH"))
    if pdl is not None:
        candidates.append((float(pdl), "PDL"))

    if side == "CE":
        above = [(p, src) for p, src in candidates if p > entry + min_dist]
        if not above:
            return None, None
        tgt, src = min(above, key=lambda x: x[0])
        return tgt, src

    below = [(p, src) for p, src in candidates if p < entry - min_dist]
    if not below:
        return None, None
    tgt, src = max(below, key=lambda x: x[0])
    return tgt, src
