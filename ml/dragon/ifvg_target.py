"""
ifvg_target.py
==============
Structural target resolution for IFVG + Body Break trades.

Side-aware magnets (correct structural usage):
  CE (long / call):  BSL | Bearish OB | opposing/unfilled BearFVG | PDH
  PE (short / put):  SSL | Bullish OB | opposing/unfilled BullFVG | PDL

Also supports GapFill of an opposing FVG still ahead of price.

Filters:
  - level must be beyond entry by min_dist
  - level should still be unmitigated (not already traded through)
  - optional R:R gate vs mid-FVG SL (reward / risk >= min_rr)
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
                    "gap_low": float(c1["high"]),
                    "gap_high": float(c3["low"]),
                    "end_idx": i + 2,
                }
            )
        elif c3["high"] < c1["low"]:
            fvgs.append(
                {
                    "idx": i + 1,
                    "type": "BearFVG",
                    "gap_low": float(c3["high"]),
                    "gap_high": float(c1["low"]),
                    "end_idx": i + 2,
                }
            )
    return fvgs


def find_swing_pivots(
    candles: List[dict], lookback: int = 40, strength: int = 3
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """
    Return (swing_highs, swing_lows) as (index, price) using local extrema.
    BSL ≈ swing highs; SSL ≈ swing lows.
    """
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
            highs.append((i, float(h)))
        if all(l < c["low"] for c in left) and all(l <= c["low"] for c in right):
            lows.append((i, float(l)))
    return highs, lows


def find_order_blocks(
    candles: List[dict], lookback: int = 40
) -> Tuple[List[dict], List[dict]]:
    """
    Approximate OBs with displacement:
      Bullish OB → last red candle before impulsive green (demand)
      Bearish OB → last green candle before impulsive red (supply)

    Returns (bullish_obs, bearish_obs) dicts with zone + index.
    """
    bull_obs, bear_obs = [], []
    n = len(candles)
    start = max(1, n - lookback)
    for i in range(start, n):
        c = candles[i]
        prev = candles[i - 1]
        c_body = abs(c["close"] - c["open"])
        p_body = abs(prev["close"] - prev["open"])
        if p_body <= 0:
            continue

        # Impulsive green after red → bullish OB at prev (demand)
        if c["close"] > c["open"] and prev["close"] < prev["open"]:
            if c_body >= p_body * 0.8 and c["close"] > body_top(prev):
                bull_obs.append(
                    {
                        "idx": i - 1,
                        "type": "BullOB",
                        "low": body_bot(prev),
                        "high": body_top(prev),
                        "level": body_bot(prev),  # demand floor as magnet/ref
                    }
                )

        # Impulsive red after green → bearish OB at prev (supply)
        if c["close"] < c["open"] and prev["close"] > prev["open"]:
            if c_body >= p_body * 0.8 and c["close"] < body_bot(prev):
                bear_obs.append(
                    {
                        "idx": i - 1,
                        "type": "BearOB",
                        "low": body_bot(prev),
                        "high": body_top(prev),
                        "level": body_top(prev),  # supply ceiling as magnet/ref
                    }
                )
    return bull_obs, bear_obs


def stop_loss_from_middle(mid_candle: dict, side: str) -> float:
    """SL at C2 (middle FVG candle) body: CE → body low, PE → body high."""
    if side == "CE":
        return min(mid_candle["open"], mid_candle["close"])
    return max(mid_candle["open"], mid_candle["close"])


def _is_mitigated_level(
    candles: List[dict], after_idx: int, level: float, side: str
) -> bool:
    """
    A CE target above is mitigated if any later candle traded up through it (high >= level).
    A PE target below is mitigated if any later candle traded down through it (low <= level).
    """
    for c in candles[after_idx + 1 :]:
        if side == "CE" and c["high"] >= level:
            return True
        if side == "PE" and c["low"] <= level:
            return True
    return False


def _fvg_unfilled(candles: List[dict], fvg: dict) -> bool:
    """
    BullFVG unfilled while later lows stay above gap_low.
    BearFVG unfilled while later highs stay below gap_high.
    """
    for c in candles[fvg["end_idx"] + 1 :]:
        if fvg["type"] == "BullFVG" and c["low"] <= fvg["gap_low"]:
            return False
        if fvg["type"] == "BearFVG" and c["high"] >= fvg["gap_high"]:
            return False
    return True


def _passes_rr(
    side: str,
    entry: float,
    target: float,
    sl_spot: Optional[float],
    min_rr: float,
) -> bool:
    if sl_spot is None or min_rr <= 0:
        return True
    if side == "CE":
        risk = entry - sl_spot
        reward = target - entry
    else:
        risk = sl_spot - entry
        reward = entry - target
    if risk <= 0:
        return False
    return (reward / risk) >= min_rr


def collect_structural_candidates(
    candles: List[dict],
    side: str,
    entry: float,
    pdh: Optional[float] = None,
    pdl: Optional[float] = None,
    lookback: int = 80,
    strength: int = 3,
) -> List[Tuple[float, str]]:
    """
    Build side-aware structural candidates still ahead of entry.

    CE → BSL, BearOB, BearFVG (gap_low / GapFill mid), PDH
    PE → SSL, BullOB, BullFVG (gap_high / GapFill mid), PDL
    """
    side = side.upper()
    candidates: List[Tuple[float, str]] = []
    n = len(candles)
    if n == 0:
        return candidates

    window = candles[-lookback:] if lookback and lookback < n else candles
    # Index offset when slicing lookback window for mitigation checks on full series
    offset = n - len(window)

    swing_h, swing_l = find_swing_pivots(window, lookback=len(window), strength=strength)
    bull_obs, bear_obs = find_order_blocks(window, lookback=len(window))
    fvgs = find_fvgs(window)

    if side == "CE":
        # BSL = swing highs above entry, still unmitigated on full series
        for i, price in swing_h:
            abs_i = i + offset
            if price > entry and not _is_mitigated_level(candles, abs_i, price, "CE"):
                candidates.append((price, "BSL"))

        # Bearish OB (supply) above entry
        for ob in bear_obs:
            lvl = ob["level"]
            abs_i = ob["idx"] + offset
            if lvl > entry and not _is_mitigated_level(candles, abs_i, lvl, "CE"):
                candidates.append((lvl, "OB"))

        # Opposing / unfilled BearFVG above — magnet at gap_low; GapFill at mid
        for fvg in fvgs:
            if fvg["type"] != "BearFVG":
                continue
            if not _fvg_unfilled(window, fvg):
                continue
            if fvg["gap_low"] > entry:
                candidates.append((fvg["gap_low"], "FVG"))
                mid = (fvg["gap_low"] + fvg["gap_high"]) / 2.0
                if mid > entry:
                    candidates.append((mid, "GapFill"))

        if pdh is not None and float(pdh) > entry:
            candidates.append((float(pdh), "PDH"))

    else:  # PE
        for i, price in swing_l:
            abs_i = i + offset
            if price < entry and not _is_mitigated_level(candles, abs_i, price, "PE"):
                candidates.append((price, "SSL"))

        for ob in bull_obs:
            lvl = ob["level"]
            abs_i = ob["idx"] + offset
            if lvl < entry and not _is_mitigated_level(candles, abs_i, lvl, "PE"):
                candidates.append((lvl, "OB"))

        for fvg in fvgs:
            if fvg["type"] != "BullFVG":
                continue
            if not _fvg_unfilled(window, fvg):
                continue
            if fvg["gap_high"] < entry:
                candidates.append((fvg["gap_high"], "FVG"))
                mid = (fvg["gap_low"] + fvg["gap_high"]) / 2.0
                if mid < entry:
                    candidates.append((mid, "GapFill"))

        if pdl is not None and float(pdl) < entry:
            candidates.append((float(pdl), "PDL"))

    return candidates


def resolve_target(
    candles: List[dict],
    side: str,
    entry: float,
    pdh: Optional[float] = None,
    pdl: Optional[float] = None,
    min_dist: float = 0.0,
    lookback: int = 80,
    sl_spot: Optional[float] = None,
    min_rr: float = 1.0,
    strength: int = 3,
) -> Tuple[Optional[float], Optional[str]]:
    """
    Nearest side-aware structural level beyond entry that also clears:
      - min_dist from entry
      - min_rr vs mid-FVG SL (when sl_spot provided)

    CE → nearest ABOVE; PE → nearest BELOW.
    """
    side = side.upper()
    raw = collect_structural_candidates(
        candles,
        side=side,
        entry=entry,
        pdh=pdh,
        pdl=pdl,
        lookback=lookback,
        strength=strength,
    )

    filtered: List[Tuple[float, str]] = []
    for price, src in raw:
        if side == "CE":
            if price < entry + min_dist:
                continue
        else:
            if price > entry - min_dist:
                continue
        if not _passes_rr(side, entry, price, sl_spot, min_rr):
            continue
        filtered.append((price, src))

    if not filtered:
        return None, None

    if side == "CE":
        tgt, src = min(filtered, key=lambda x: x[0])
    else:
        tgt, src = max(filtered, key=lambda x: x[0])
    return float(tgt), src
