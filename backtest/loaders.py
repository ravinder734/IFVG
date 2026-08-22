"""
Load 5-minute (or any OHLC) candles from Volrix-style CSV/Parquet, Yahoo, or JSON.

Volrix exports and typical Indian vendors use several header spellings.
This loader normalizes them to:
  time (naive IST datetime), open, high, low, close, volume (optional)
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
from typing import Iterable, List, Optional

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

_TIME_KEYS = (
    "datetime",
    "date_time",
    "timestamp",
    "time",
    "ts",
    "candle_time",
    "dt",
)
_DATE_KEYS = ("date", "trade_date", "trading_date")
_CLOCK_KEYS = ("time", "clock", "bar_time")
_OPEN = ("open", "o", "open_price")
_HIGH = ("high", "h", "high_price")
_LOW = ("low", "l", "low_price")
_CLOSE = ("close", "c", "close_price", "ltp")
_VOL = ("volume", "vol", "qty", "traded_qty")
_SYM = ("symbol", "ticker", "underlying", "index")


def _norm_key(k: str) -> str:
    return (
        str(k)
        .strip()
        .lower()
        .replace(" ", "_")
        .replace("-", "_")
        .replace("/", "_")
    )


def _pick(row: dict, names: Iterable[str]):
    for n in names:
        if n in row and row[n] not in (None, ""):
            return row[n]
    return None


def _parse_ts(value) -> Optional[dt.datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        ts = value
    else:
        s = str(value).strip()
        ts = None
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d-%m-%Y %H:%M:%S",
            "%d/%m/%Y %H:%M:%S",
            "%Y%m%d %H:%M:%S",
            "%Y%m%d %H:%M",
            "%d-%b-%Y %H:%M:%S",
        ):
            try:
                ts = dt.datetime.strptime(s[:19].replace("T", " ") if "T" in s else s, fmt)
                break
            except ValueError:
                continue
        if ts is None:
            try:
                ts = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                return None
    if ts.tzinfo is not None:
        ts = ts.astimezone(IST).replace(tzinfo=None)
    return ts


def _parse_date(value) -> Optional[dt.date]:
    if value is None or value == "":
        return None
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return value
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y%m%d", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(s[:11].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _parse_clock(value) -> Optional[dt.time]:
    if value is None or value == "":
        return None
    if isinstance(value, dt.time):
        return value
    s = str(value).strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return dt.datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    return None


def _f(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def row_to_candle(raw: dict, symbol_filter: Optional[str] = None) -> Optional[dict]:
    row = {_norm_key(k): v for k, v in raw.items()}
    if symbol_filter:
        raw_sym = _pick(row, _SYM)
        if raw_sym:
            wanted = symbol_filter.upper().replace(" ", "").replace("_", "")
            got = str(raw_sym).upper().replace(" ", "").replace("_", "")
            aliases = {
                "NIFTY": {"NIFTY", "NIFTY50", "NIFTY50INDEX", "^NSEI", "NSEI"},
                "BANKNIFTY": {
                    "BANKNIFTY",
                    "BANKNIFTYINDEX",
                    "^NSEBANK",
                    "NSEBANK",
                    "NIFTYBANK",
                },
            }
            allowed = aliases.get(wanted, {wanted}) | {wanted}
            if got not in allowed:
                return None

    ts = _parse_ts(_pick(row, _TIME_KEYS))
    if ts is None:
        d = _parse_date(_pick(row, _DATE_KEYS))
        t = _parse_clock(_pick(row, _CLOCK_KEYS))
        if d is None or t is None:
            return None
        ts = dt.datetime.combine(d, t)

    o, h, l, c = (
        _f(_pick(row, _OPEN)),
        _f(_pick(row, _HIGH)),
        _f(_pick(row, _LOW)),
        _f(_pick(row, _CLOSE)),
    )
    if None in (o, h, l, c):
        return None
    vol = _f(_pick(row, _VOL))
    candle = {
        "time": ts,
        "open": float(o),
        "high": float(h),
        "low": float(l),
        "close": float(c),
    }
    if vol is not None:
        candle["volume"] = float(vol)
    return candle


def load_csv(path: str, symbol: Optional[str] = None) -> List[dict]:
    candles: List[dict] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        lines = [ln for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]
        reader = csv.DictReader(lines)
        for raw in reader:
            c = row_to_candle(raw, symbol_filter=symbol)
            if c:
                candles.append(c)
    candles.sort(key=lambda x: x["time"])
    return candles


def load_json(path: str, symbol: Optional[str] = None) -> List[dict]:
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    rows = payload if isinstance(payload, list) else payload.get("candles") or payload.get("data") or []
    candles = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        c = row_to_candle(raw, symbol_filter=symbol)
        if c:
            candles.append(c)
    candles.sort(key=lambda x: x["time"])
    return candles


def load_any(path: str, symbol: Optional[str] = None) -> List[dict]:
    lower = path.lower()
    if lower.endswith(".json"):
        return load_json(path, symbol)
    return load_csv(path, symbol)


def discover_volrix_files(root: str) -> List[str]:
    if not os.path.isdir(root):
        return []
    out = []
    for dirpath, _, files in os.walk(root):
        for name in files:
            if name.lower().endswith((".csv", ".json")):
                out.append(os.path.join(dirpath, name))
    return sorted(out)


def resample_ohlc(candles: List[dict], tf_minutes: int) -> List[dict]:
    """Resample 1-minute (or mixed) bars to tf_minutes buckets (IST naive)."""
    if tf_minutes <= 1:
        return list(candles)
    buckets = {}
    order = []
    for c in candles:
        ts = c["time"]
        minute = (ts.minute // tf_minutes) * tf_minutes
        key = ts.replace(minute=minute, second=0, microsecond=0)
        if key not in buckets:
            buckets[key] = {
                "time": key,
                "open": c["open"],
                "high": c["high"],
                "low": c["low"],
                "close": c["close"],
                "volume": float(c.get("volume") or 0),
            }
            order.append(key)
        else:
            b = buckets[key]
            b["high"] = max(b["high"], c["high"])
            b["low"] = min(b["low"], c["low"])
            b["close"] = c["close"]
            b["volume"] = float(b.get("volume") or 0) + float(c.get("volume") or 0)
    return [buckets[k] for k in order]


def filter_session(candles: List[dict], start=dt.time(9, 15), end=dt.time(15, 30)) -> List[dict]:
    return [c for c in candles if start <= c["time"].time() <= end]


def fetch_yahoo(symbol: str, interval: str = "5m", period: str = "60d") -> List[dict]:
    """
    Pull recent NSE index bars from Yahoo as a stand-in when Volrix files
    are not in the repo. BANKNIFTY=^NSEBANK, NIFTY=^NSEI.
    """
    import pandas as pd  # type: ignore
    import yfinance as yf  # type: ignore

    ticker = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK"}[symbol.upper()]
    df = yf.download(
        ticker,
        interval=interval,
        period=period,
        auto_adjust=False,
        progress=False,
        threads=False,
    )
    if df is None or df.empty:
        return []
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[0] for c in df.columns]
    candles = []
    for idx, row in df.iterrows():
        ts = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
        if getattr(ts, "tzinfo", None) is not None:
            ts = ts.astimezone(IST).replace(tzinfo=None)
        o, h, l, c = (
            float(row["Open"]),
            float(row["High"]),
            float(row["Low"]),
            float(row["Close"]),
        )
        if any(v != v for v in (o, h, l, c)):  # NaN
            continue
        vol = float(row["Volume"]) if "Volume" in row and row["Volume"] == row["Volume"] else 0.0
        candles.append(
            {"time": ts, "open": o, "high": h, "low": l, "close": c, "volume": vol}
        )
    return filter_session(candles)
