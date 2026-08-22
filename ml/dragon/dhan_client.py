"""
dhan_client.py
==============
Broker / market-data client for the Dragon IFVG engine.

Production deployments replace the stub helpers with real Dhan SDK calls.
This module keeps a stable API so the strategy engine can be unit-tested offline.
"""
from __future__ import annotations

import datetime
import logging
import os
from typing import Dict, List, Optional

log = logging.getLogger("dhan_client")

# NSE index security IDs (Dhan convention)
_INDEX_IDS = {
    "NIFTY": "13",
    "BANKNIFTY": "25",
}

_LOT_SIZES = {
    "NIFTY": 75,
    "BANKNIFTY": 30,
}

_ATM_STEP = {
    "NIFTY": 50,
    "BANKNIFTY": 100,
}

# In-memory paper book for offline / paper mode
_PAPER_ORDERS: List[dict] = []
_MOCK_SPOT: Dict[str, float] = {"NIFTY": 24500.0, "BANKNIFTY": 52000.0}
_MOCK_OPTION_LTP: Dict[str, float] = {}


def get_lot_size(symbol: str) -> int:
    return int(_LOT_SIZES.get(symbol.upper(), 75))


def get_atm_step(symbol: str) -> int:
    return int(_ATM_STEP.get(symbol.upper(), 50))


def get_index_security_ids(symbols: List[str]) -> Dict[str, str]:
    return {s.upper(): _INDEX_IDS.get(s.upper(), "") for s in symbols}


def fetch_historical_candles(
    security_id,
    exchange_segment: str,
    instrument: str,
    from_date: datetime.date,
    to_date: datetime.date,
    interval: int = 5,
) -> List[dict]:
    """
    Return OHLC candles. Offline stub returns [].
    Set DRAGON_MOCK_CANDLES=1 to synthesize a short series for smoke tests.
    """
    if os.getenv("DRAGON_MOCK_CANDLES") != "1":
        return []
    # Synthesize a few 5-min candles ending before now
    base = _MOCK_SPOT.get("NIFTY", 24500.0)
    now = datetime.datetime.now().replace(second=0, microsecond=0)
    candles = []
    for i in range(40, 0, -1):
        t = now - datetime.timedelta(minutes=5 * i)
        o = base + (i % 5) * 2
        c = o + (1 if i % 2 == 0 else -1)
        h = max(o, c) + 3
        l = min(o, c) - 3
        candles.append({"time": t, "open": o, "high": h, "low": l, "close": c})
    return candles


def get_spot_ltp(security_id) -> Optional[float]:
    sid = str(security_id or "")
    for sym, iid in _INDEX_IDS.items():
        if iid == sid:
            return _MOCK_SPOT.get(sym)
    return None


def get_option_ltp(sec_id) -> Optional[float]:
    return _MOCK_OPTION_LTP.get(str(sec_id), 120.0)


def set_mock_spot(symbol: str, price: float) -> None:
    _MOCK_SPOT[symbol.upper()] = float(price)


def set_mock_option_ltp(sec_id, price: float) -> None:
    _MOCK_OPTION_LTP[str(sec_id)] = float(price)


def nearest_expiry(index_security_id=None) -> Optional[str]:
    """Return next Thursday (weekly expiry convention) as YYYY-MM-DD."""
    today = datetime.date.today()
    # Thursday = 3
    days_ahead = (3 - today.weekday()) % 7
    if days_ahead == 0 and datetime.datetime.now().time() >= datetime.time(15, 30):
        days_ahead = 7
    exp = today + datetime.timedelta(days=days_ahead or 7)
    return exp.isoformat()


def option_security_id(symbol: str, strike: int, opt_type: str, expiry: str):
    """Deterministic fake option id for paper / tests."""
    if not expiry:
        return None
    return f"{symbol.upper()}_{expiry}_{int(strike)}_{opt_type.upper()}"


def place_order(sec_id, qty, txn, ref_price=0.0, paper=True) -> dict:
    order = {
        "status": "success",
        "orderId": f"PAPER-{len(_PAPER_ORDERS)+1}",
        "securityId": str(sec_id),
        "qty": int(qty),
        "transactionType": txn,
        "price": float(ref_price or 0),
        "paper": bool(paper),
        "remarks": "paper fill" if paper else "live submit",
    }
    _PAPER_ORDERS.append(order)
    log.info(
        "ORDER %s %s qty=%s ref=%.2f paper=%s",
        txn,
        sec_id,
        qty,
        ref_price or 0,
        paper,
    )
    return order


def paper_orders() -> List[dict]:
    return list(_PAPER_ORDERS)


def clear_paper_orders() -> None:
    _PAPER_ORDERS.clear()
