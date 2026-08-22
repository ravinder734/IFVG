"""
dragon_ifvg_strategy.py
=======================
Standalone IFVG + Body Break Strategy Engine for Dragon Trading System
Symbol : NIFTY / BANKNIFTY
Chart  : SPOT, 5-minute candles (priority TF)

IFVG + Body Break strategy.
ENTRY:
  CE: BearFVG (real gap down, C1.low > C3.high) + any subsequent GREEN candle
      closes above C2 (bear candle) body top.
  PE: BullFVG (real gap up, C3.low > C1.high) + any subsequent RED candle
      closes below C2 (bull candle) body bottom.
TARGET: nearest structural level above/below entry:
  OB | FVG | BSL (swing highs) | SSL (swing lows) | PDH | PDL | GapFill.
STOP LOSS: C2 (middle FVG candle) body — CE: body low, PE: body high.
  Exit when spot candle LOW <= SL (CE) or HIGH >= SL (PE).
TRADE MGMT: 1 open trade per symbol; force close 3:20 PM IST.
"""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import math
import os
import signal
import sys
import threading
import time

import requests

# ---------------------------------------------------------------------------
# Paths — portable (no hardcoded /root/nifty-ai)
# ---------------------------------------------------------------------------
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_PKG_ROOT = os.path.abspath(os.path.join(_THIS_DIR, "..", ".."))  # repo root
BASE_DIR = os.environ.get("NIFTY_AI_ROOT", _PKG_ROOT)
LOG_DIR = os.path.join(BASE_DIR, "ml", "dragon", "logs")
DATA_DIR = os.path.join(BASE_DIR, "data", "live_signals")

for _p in (BASE_DIR, _THIS_DIR, os.path.join(BASE_DIR, "ml", "dragon")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
parser = argparse.ArgumentParser(description="Dragon IFVG + Body Break engine")
parser.add_argument("--symbol", default="NIFTY", choices=["NIFTY", "BANKNIFTY"])
parser.add_argument("--paper", action="store_true", default=True)
parser.add_argument("--live", dest="paper", action="store_false")
parser.add_argument("--qty", type=int, default=None, help="Override lot quantity")
parser.add_argument(
    "--poll-only",
    action="store_true",
    default=False,
    help="Disable WS candle building; use REST poll loop only (avoids double-push)",
)
args, _ = parser.parse_known_args()

SYMBOL = args.symbol
PAPER = args.paper
POLL_ONLY = args.poll_only

# ---------------------------------------------------------------------------
# Imports (after path setup)
# ---------------------------------------------------------------------------
import dhan_client as _dc  # noqa: E402
from dhan_client import get_lot_size  # noqa: E402

LOT_QTY = get_lot_size(SYMBOL)
LOT_SIZE = args.qty or LOT_QTY

log_file = os.path.join(LOG_DIR, f"dragon_ifvg_{SYMBOL.lower()}.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [IFVG-%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(log_file), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("dragon_ifvg")

try:
    from ifvg_ml import IFVGTargetModel
except Exception as _e:  # pragma: no cover
    IFVGTargetModel = None
    log.warning("ifvg_ml not loaded (%s)", _e)

try:
    from ifvg_target import resolve_target as structural_target
    from ifvg_target import stop_loss_from_middle
except Exception as _e:  # pragma: no cover
    structural_target = None
    stop_loss_from_middle = None
    log.warning("ifvg_target not loaded (%s) — falling back to swing target / zone SL", _e)


def place_order(sec_id, qty, txn, ref_price=0.0):
    return _dc.place_order(sec_id, qty, txn, ref_price=ref_price, paper=PAPER)


try:
    import config.settings as S

    DHAN_CLIENT_ID = S.DHAN_CLIENT_ID
    DHAN_ACCESS_TOKEN = S.DHAN_ACCESS_TOKEN
    DASHBOARD_CAPITAL_URL = S.DASHBOARD_CAPITAL_URL
    DEFAULT_CAPITAL_FALLBACK = S.DEFAULT_CAPITAL_FALLBACK
    LIVE_TRADING_ENABLED = getattr(S, "LIVE_TRADING_ENABLED", False)
    MAX_DAILY_LOSS_PTS = getattr(S, "MAX_DAILY_LOSS_PTS", 80.0)
    MAX_TRADES_PER_DAY = getattr(S, "MAX_TRADES_PER_DAY", 3)
    MIN_RR = getattr(S, "IFVG_MIN_RR", 1.0)
    MIN_TARGET_PTS = getattr(S, "IFVG_MIN_TARGET_PTS", 20)
    MIN_GAP_PTS = getattr(S, "IFVG_MIN_GAP_PTS", 0.0)
    MIN_C2_BODY_PTS = getattr(S, "IFVG_MIN_C2_BODY_PTS", 0.0)
    _fe = getattr(S, "IFVG_FIRST_ENTRY", "09:45")
    _le = getattr(S, "IFVG_LAST_ENTRY", "15:00")
except Exception:  # pragma: no cover
    DHAN_CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "")
    DHAN_ACCESS_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "")
    DASHBOARD_CAPITAL_URL = "http://localhost:8000/api/capital"
    DEFAULT_CAPITAL_FALLBACK = 50000.0
    LIVE_TRADING_ENABLED = os.getenv("I_UNDERSTAND_LIVE_TRADING", "").strip() == "1"
    MAX_DAILY_LOSS_PTS = float(os.getenv("MAX_DAILY_LOSS_PTS", "80"))
    MAX_TRADES_PER_DAY = int(os.getenv("MAX_TRADES_PER_DAY", "3"))
    MIN_RR = float(os.getenv("IFVG_MIN_RR", "1.0"))
    MIN_TARGET_PTS = float(os.getenv("IFVG_MIN_TARGET_PTS", "20"))
    MIN_GAP_PTS = float(os.getenv("IFVG_MIN_GAP_PTS", "0"))
    MIN_C2_BODY_PTS = float(os.getenv("IFVG_MIN_C2_BODY_PTS", "0"))
    _fe = os.getenv("IFVG_FIRST_ENTRY", "09:45")
    _le = os.getenv("IFVG_LAST_ENTRY", "15:00")
    try:
        DHAN_ACCESS_TOKEN = open(
            os.path.join(DATA_DIR, "dhan_token.txt")
        ).read().strip() or DHAN_ACCESS_TOKEN
    except Exception:
        pass

# Env overlays (VPS systemd can tighten filters without editing config/settings.py)
if os.getenv("IFVG_MIN_RR"):
    MIN_RR = float(os.getenv("IFVG_MIN_RR"))
if os.getenv("IFVG_MIN_TARGET_PTS"):
    MIN_TARGET_PTS = float(os.getenv("IFVG_MIN_TARGET_PTS"))
if os.getenv("IFVG_MIN_GAP_PTS"):
    MIN_GAP_PTS = float(os.getenv("IFVG_MIN_GAP_PTS"))
if os.getenv("IFVG_MIN_C2_BODY_PTS"):
    MIN_C2_BODY_PTS = float(os.getenv("IFVG_MIN_C2_BODY_PTS"))
if os.getenv("IFVG_LAST_ENTRY"):
    _le = os.getenv("IFVG_LAST_ENTRY")
if os.getenv("IFVG_FIRST_ENTRY"):
    _fe = os.getenv("IFVG_FIRST_ENTRY")
if os.getenv("MAX_DAILY_LOSS_PTS"):
    MAX_DAILY_LOSS_PTS = float(os.getenv("MAX_DAILY_LOSS_PTS"))
if os.getenv("MAX_TRADES_PER_DAY"):
    MAX_TRADES_PER_DAY = int(os.getenv("MAX_TRADES_PER_DAY"))

# ---------------------------------------------------------------------------
# Strategy constants
# ---------------------------------------------------------------------------
CANDLE_TF_MIN = 5
WARMUP_CANDLES = 20
SWING_LOOKBACK = 40
SWING_STRENGTH = 3
IFVG_FWD_SCAN = 20
try:
    hh, mm = [int(x) for x in str(_le).split(":")[:2]]
    LAST_ENTRY_TIME = datetime.time(hh, mm)
except Exception:
    LAST_ENTRY_TIME = datetime.time(13, 30)
try:
    hh, mm = [int(x) for x in str(_fe).split(":")[:2]]
    FIRST_ENTRY_TIME = datetime.time(hh, mm)
except Exception:
    FIRST_ENTRY_TIME = datetime.time(9, 45)

INDEX_SECURITY = _dc.get_index_security_ids(["NIFTY", "BANKNIFTY"])

MARKET_OPEN = datetime.time(9, 15)
FORCE_EXIT_TIME = datetime.time(15, 20)
MARKET_CLOSE = datetime.time(15, 30)

FORCE_CLOSE_FLAG = os.path.join(DATA_DIR, f"force_close_ifvg_{SYMBOL.lower()}.flag")
STATUS_FILE = os.path.join(DATA_DIR, f"dragon_ifvg_status_{SYMBOL}.json")


# ---------------------------------------------------------------------------
# Capital helpers
# ---------------------------------------------------------------------------
def get_available_capital(strategy_key: str) -> float:
    """Fetch available capital for this strategy from the dashboard /api/capital."""
    try:
        r = requests.get(DASHBOARD_CAPITAL_URL, timeout=3)
        r.raise_for_status()
        for st in r.json():
            if st.get("strategy") == strategy_key:
                return float(st["available"])
    except Exception:
        pass
    return float(DEFAULT_CAPITAL_FALLBACK)


def calc_lots_from_capital(strategy_key: str, premium: float, lot_qty: int) -> int:
    """Return tradable quantity (lots * lot_qty) sized to available capital."""
    avail = get_available_capital(strategy_key)
    if premium <= 0 or lot_qty <= 0:
        return lot_qty
    lots = max(1, math.floor(avail / (premium * lot_qty)))
    return lots * lot_qty


# ---------------------------------------------------------------------------
# Candle builder
# ---------------------------------------------------------------------------
class CandleBuilder:
    def __init__(self, tf_minutes: int = 5):
        self.tf = tf_minutes
        self.candles = []
        self._o = self._h = self._l = self._c = None
        self._start = None
        self._lock = threading.Lock()

    def _bucket(self, ts: datetime.datetime) -> datetime.datetime:
        # Normalize aware → naive local for consistent bucketing
        if getattr(ts, "tzinfo", None) is not None:
            ts = ts.replace(tzinfo=None)
        m = (ts.minute // self.tf) * self.tf
        return ts.replace(minute=m, second=0, microsecond=0)

    def push(self, price: float, ts: datetime.datetime):
        with self._lock:
            bucket = self._bucket(ts)
            if self._start is None:
                self._begin(bucket, price)
                return None
            if bucket == self._start:
                self._h = max(self._h, price)
                self._l = min(self._l, price)
                self._c = price
                return None
            closed = {
                "time": self._start,
                "open": self._o,
                "high": self._h,
                "low": self._l,
                "close": self._c,
            }
            self.candles.append(closed)
            self._begin(bucket, price)
            return closed

    def _begin(self, bucket, price):
        self._start = bucket
        self._o = self._h = self._l = self._c = price


# ---------------------------------------------------------------------------
# Candle helpers / FVG / swings
# ---------------------------------------------------------------------------
def body_top(c):
    return max(c["open"], c["close"])


def body_bot(c):
    return min(c["open"], c["close"])


def is_green(c):
    return c["close"] > c["open"]


def is_red(c):
    return c["close"] < c["open"]


def find_fvgs(candles):
    """
    Valid FVG: real price gap — no overlap between C1 and C3.
    BullFVG: C3.low > C1.high  (gap up)
    BearFVG: C3.high < C1.low  (gap down)  ≡ C1.low > C3.high
    """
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


def find_swing_high(candles, before_idx, lookback, strength):
    """Highest swing pivot (local extremum) before before_idx; fallback to raw max."""
    start = max(0, before_idx - lookback)
    window = candles[start:before_idx]
    if not window:
        return None
    if strength < 1 or len(window) < strength * 2 + 1:
        return max(c["high"] for c in window)
    pivots = []
    for i in range(strength, len(window) - strength):
        h = window[i]["high"]
        left = window[i - strength : i]
        right = window[i + 1 : i + 1 + strength]
        if all(h > c["high"] for c in left) and all(h >= c["high"] for c in right):
            pivots.append(h)
    return max(pivots) if pivots else max(c["high"] for c in window)


def find_swing_low(candles, before_idx, lookback, strength):
    """Lowest swing pivot (local extremum) before before_idx; fallback to raw min."""
    start = max(0, before_idx - lookback)
    window = candles[start:before_idx]
    if not window:
        return None
    if strength < 1 or len(window) < strength * 2 + 1:
        return min(c["low"] for c in window)
    pivots = []
    for i in range(strength, len(window) - strength):
        l = window[i]["low"]
        left = window[i - strength : i]
        right = window[i + 1 : i + 1 + strength]
        if all(l < c["low"] for c in left) and all(l <= c["low"] for c in right):
            pivots.append(l)
    return min(pivots) if pivots else min(c["low"] for c in window)


def detect_ifvg_signal(candles, consumed_zones=None, session_start_idx=0):
    """
    IFVG Rules:
    - BearFVG (gap down): C1.low > C3.high (real gap, no overlap)
      Trigger: any subsequent GREEN candle closes above C2 body top → CE
    - BullFVG (gap up): C3.low > C1.high (real gap, no overlap)
      Trigger: any subsequent RED candle closes below C2 body bottom → PE
    Trigger can be any candle after the FVG forms (within IFVG_FWD_SCAN).
    """
    if consumed_zones is None:
        consumed_zones = set()
    n = len(candles)
    # Need C1+C2+C3 for an FVG plus at least one subsequent trigger candle
    if n - session_start_idx < 4:
        return None
    trig_idx = n - 1
    trig = candles[trig_idx]

    # Exclude trigger candle from FVG formation window
    scan = candles[session_start_idx:trig_idx]
    if len(scan) < 3:
        return None
    fvgs = find_fvgs(scan)
    fvgs = [{**f, "idx": f["idx"] + session_start_idx} for f in fvgs]
    if not fvgs:
        return None

    if is_green(trig):
        for fvg in reversed(fvgs):
            if fvg["type"] != "BearFVG":
                continue
            if trig_idx - fvg["idx"] > IFVG_FWD_SCAN:
                continue
            key = (round(fvg["gap_low"], 1), round(fvg["gap_high"], 1), "CE")
            if key in consumed_zones:
                continue
            c2 = candles[fvg["idx"]]
            if trig["close"] > body_top(c2):
                sl = (
                    stop_loss_from_middle(c2, "CE")
                    if stop_loss_from_middle
                    else min(c2["open"], c2["close"])
                )
                return {
                    "side": "CE",
                    "trigger_time": trig["time"],
                    "entry_spot": trig["close"],
                    "ifvg_low": fvg["gap_low"],
                    "ifvg_high": fvg["gap_high"],
                    "sl_ref_spot": fvg["gap_low"],
                    "zone_key": key,
                    "trig_idx": trig_idx,
                    "mid_idx": fvg["idx"],
                    "sl_spot": sl,
                    "pattern": "IFVG+BodyBreak",
                }

    if is_red(trig):
        for fvg in reversed(fvgs):
            if fvg["type"] != "BullFVG":
                continue
            if trig_idx - fvg["idx"] > IFVG_FWD_SCAN:
                continue
            key = (round(fvg["gap_low"], 1), round(fvg["gap_high"], 1), "PE")
            if key in consumed_zones:
                continue
            c2 = candles[fvg["idx"]]
            if trig["close"] < body_bot(c2):
                sl = (
                    stop_loss_from_middle(c2, "PE")
                    if stop_loss_from_middle
                    else max(c2["open"], c2["close"])
                )
                return {
                    "side": "PE",
                    "trigger_time": trig["time"],
                    "entry_spot": trig["close"],
                    "ifvg_low": fvg["gap_low"],
                    "ifvg_high": fvg["gap_high"],
                    "sl_ref_spot": fvg["gap_high"],
                    "zone_key": key,
                    "trig_idx": trig_idx,
                    "mid_idx": fvg["idx"],
                    "sl_spot": sl,
                    "pattern": "IFVG+BodyBreak",
                }
    return None


def check_exit(side, candle, sl_spot):
    """Touch = exit (inclusive)."""
    if side == "CE":
        if candle["low"] <= sl_spot:
            return "SL_MID_FVG_CANDLE"
    else:
        if candle["high"] >= sl_spot:
            return "SL_MID_FVG_CANDLE"
    return None


# ---------------------------------------------------------------------------
# Market data wrappers
# ---------------------------------------------------------------------------
def fetch_historical_candles(symbol, days_back=3):
    sec = INDEX_SECURITY.get(symbol)
    today = datetime.date.today()
    from_d = today - datetime.timedelta(days=days_back)
    candles = _dc.fetch_historical_candles(
        sec, "IDX_I", "INDEX", from_d, today, interval=CANDLE_TF_MIN
    )
    if candles:
        log.info("backfill: loaded %d candles", len(candles))
    else:
        log.warning("backfill: no candles returned")
    return candles


def get_spot_ltp(symbol):
    return _dc.get_spot_ltp(INDEX_SECURITY.get(symbol))


def get_option_ltp(sec_id):
    return _dc.get_option_ltp(sec_id)


def atm_strike(spot, symbol):
    step = _dc.get_atm_step(symbol)
    return int(round(spot / step) * step)


def nearest_expiry():
    return _dc.nearest_expiry(INDEX_SECURITY.get(SYMBOL))


def option_security_id(symbol, strike, opt_type, expiry):
    return _dc.option_security_id(symbol, strike, opt_type, expiry)


def _today():
    return datetime.date.today().isoformat()


def _trades_file():
    return os.path.join(DATA_DIR, f"dragon_ifvg_trades_{SYMBOL}_{_today()}.json")


def write_trade(trade_dict):
    try:
        existing = []
        tf = _trades_file()
        if os.path.exists(tf):
            with open(tf) as f:
                existing = json.load(f)
        existing.append(trade_dict)
        with open(tf, "w") as f:
            json.dump(existing, f, indent=2)
    except Exception as e:
        log.warning("write_trade error: %s", e)


def write_status(status_dict):
    try:
        with open(STATUS_FILE, "w") as f:
            json.dump(status_dict, f, indent=2)
    except Exception as e:
        log.warning("write_status error: %s", e)


def clear_status():
    write_status(
        {"position": 0, "status": "FLAT", "symbol": SYMBOL, "source": "DRAGON-IFVG"}
    )


# ---------------------------------------------------------------------------
# Trade state
# ---------------------------------------------------------------------------
class Trade:
    def __init__(self):
        self.reset()

    def reset(self):
        self.active = False
        self.side = None
        self.sec_id = None
        self.strike = None
        self.entry_opt = 0.0
        self.qty = LOT_SIZE
        self.ifvg_low = self.ifvg_high = 0.0
        self.sl_spot = 0.0
        self.opt_sl = self.opt_tgt = 0.0
        self.target_spot = None
        self.target_src = None
        self.entry_spot = 0.0
        self.entry_time = None
        self.expiry = ""

    def open(self, sig, sec_id, strike, entry_opt, expiry="", qty=None):
        self.active = True
        self.side = sig["side"]
        self.sec_id = sec_id
        self.strike = strike
        self.entry_opt = entry_opt
        self.ifvg_low = sig["ifvg_low"]
        self.ifvg_high = sig["ifvg_high"]
        self.sl_spot = sig["sl_spot"]
        self.target_spot = sig["target_spot"]
        self.target_src = sig.get("target_src", "?")
        self.entry_spot = sig.get("entry_spot", 0)
        self.qty = int(qty if qty is not None else LOT_SIZE)
        self.entry_time = datetime.datetime.now()
        self.expiry = expiry or ""
        d_ = 0.5 if self.side == "CE" else -0.5
        self.opt_sl = max(
            0.05, round(entry_opt + d_ * (self.sl_spot - self.entry_spot), 2)
        )
        self.opt_tgt = max(
            0.05, round(entry_opt + d_ * (self.target_spot - self.entry_spot), 2)
        )
        log.info(
            "TRADE OPEN | %s %s | opt_entry=%.2f | SL_spot=%.2f (mid-FVG) | "
            "target_spot=%s (%s) | qty=%s",
            self.side,
            strike,
            entry_opt,
            self.sl_spot,
            self.target_spot,
            self.target_src,
            self.qty,
        )
        write_status(
            {
                "position": 1,
                "status": "OPEN",
                "symbol": SYMBOL,
                "opt_type": self.side,
                "strike": strike,
                "expiry": expiry,
                "entry": round(entry_opt, 2),
                "qty": self.qty,
                "sl": self.opt_sl,
                "target": self.opt_tgt,
                "ltp": round(entry_opt, 2),
                "entry_time": str(self.entry_time),
                "pnl": 0.0,
                "source": "DRAGON-IFVG",
            }
        )

    def update_mark(self, ltp: float):
        if not self.active:
            return
        pnl = (ltp - self.entry_opt) * self.qty
        write_status(
            {
                "position": 1,
                "status": "OPEN",
                "symbol": SYMBOL,
                "opt_type": self.side,
                "strike": self.strike,
                "expiry": self.expiry,
                "entry": round(self.entry_opt, 2),
                "qty": self.qty,
                "sl": self.opt_sl,
                "target": self.opt_tgt,
                "ltp": round(ltp, 2),
                "entry_time": str(self.entry_time),
                "pnl": round(pnl, 2),
                "source": "DRAGON-IFVG",
            }
        )

    def close(self, exit_opt, reason):
        pnl = (exit_opt - self.entry_opt) * self.qty
        log.info(
            "TRADE CLOSE | %s %s | entry=%.2f exit=%.2f | PnL=%+.2f | %s",
            self.side,
            self.strike,
            self.entry_opt,
            exit_opt,
            pnl,
            reason,
        )
        now = datetime.datetime.now()
        write_trade(
            {
                "time": self.entry_time.strftime("%H:%M:%S") if self.entry_time else "",
                "symbol": SYMBOL,
                "type": self.side,
                "strike": self.strike,
                "entry": round(self.entry_opt, 2),
                "exit_price": round(exit_opt, 2),
                "exit_time": now.strftime("%H:%M:%S"),
                "sl": self.opt_sl,
                "target": self.opt_tgt,
                "ltp": round(exit_opt, 2),
                "lots": (self.qty // LOT_QTY) if LOT_QTY else 0,
                "qty": self.qty,
                "status": reason,
                "pnl": round(pnl, 2),
                "source": "DRAGON-IFVG",
                "reason": (
                    f"IFVG+BodyBreak | {self.side} | tgt={self.target_src} | "
                    f"SL_spot={self.sl_spot:.0f} (mid-FVG)"
                ),
                "paper": PAPER,
            }
        )
        clear_status()
        self.reset()


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class IFVGEngine:
    def __init__(self, use_ws: bool = True):
        self.cb = CandleBuilder(CANDLE_TF_MIN)
        self.trade = Trade()
        self.consumed_zones = set()
        self.daily_pnl_pts = 0.0
        self.daily_trades = 0
        self._session_date = None  # reset consumed zones per day
        self.last_trade_side = None
        self._stop = threading.Event()
        self._backfilled = False
        self._candle_lock = threading.Lock()  # serialize on_candle_close
        self._use_ws = use_ws and not POLL_ONLY

        self.target_model = None
        if IFVGTargetModel is not None:
            try:
                self.target_model = IFVGTargetModel(SYMBOL)
            except Exception as e:
                log.warning("target model init failed: %s", e)

        tgt_state = (
            "STRUCTURAL(OB/FVG/BSL/SSL/PDH/PDL)"
            if structural_target
            else "SWING-fallback"
        )
        log.info(
            "IFVG Engine started | %s | 5min | IFVG+BodyBreak | target=%s | "
            "SL=mid-FVG-candle | Paper=%s | lot=%s | ws=%s",
            SYMBOL,
            tgt_state,
            PAPER,
            LOT_SIZE,
            self._use_ws,
        )
        clear_status()
        self.feed = None
        self._ws_poll_fallback = False  # True while WS unhealthy (temporary)
        if self._use_ws:
            try:
                from features.ws_feed import WSPriceFeed

                self.feed = WSPriceFeed(
                    DHAN_CLIENT_ID,
                    DHAN_ACCESS_TOKEN,
                    on_tick=self._on_ws_tick,
                    on_status=self._on_ws_status,
                    base_delay=1.0,
                    max_delay=60.0,
                    stale_after=20.0,
                )
                self.feed.watch_spot(SYMBOL)
                spot_sid = INDEX_SECURITY.get(SYMBOL)
                if spot_sid:
                    self.feed.subscribe(spot_sid)
                self.feed.start()
                log.info("WS feed starting — live prices via WebSocket (auto-reconnect)")
            except Exception as e:
                log.error("WS feed init failed: %s — falling back to poll-only", e)
                self.feed = None
                self._use_ws = False

        self._seed_history()
        self._cached_expiry = nearest_expiry()
        self._expiry_refreshed = False
        log.info("Startup cache: expiry=%s lot=%s", self._cached_expiry, LOT_SIZE)

    def _on_ws_status(self, status: str):
        """WS supervisor status: connected | disconnected | reconnecting."""
        if status == "connected":
            log.info("WS status=connected — resuming WS-primary candles")
            self._ws_poll_fallback = False
            if self.feed:
                self.feed.mark_session_ok()
        elif status == "disconnected":
            log.warning("WS status=disconnected — enabling REST poll fallback")
            self._ws_poll_fallback = True
        elif status == "reconnecting":
            log.warning("WS status=reconnecting (backoff in progress)")
            self._ws_poll_fallback = True

    def _ws_healthy(self) -> bool:
        if not self._use_ws or not self.feed:
            return False
        healthy = self.feed.is_healthy()
        # Stale connection while still "connected" → treat as fallback
        if not healthy and not self._ws_poll_fallback:
            log.warning(
                "WS stale (%.1fs since tick) — temporary REST poll fallback",
                self.feed.seconds_since_tick(),
            )
            self._ws_poll_fallback = True
        elif healthy and self._ws_poll_fallback:
            log.info("WS healthy again — leaving REST poll fallback")
            self._ws_poll_fallback = False
            self.feed.mark_session_ok()
        return healthy

    def _ensure_session(self):
        """Clear consumed FVG zones when the trading day rolls over."""
        today = datetime.date.today()
        if self._session_date != today:
            if self._session_date is not None:
                log.info(
                    "New session %s — clearing %d consumed zones",
                    today,
                    len(self.consumed_zones),
                )
            self.consumed_zones.clear()
            self._session_date = today
            self._expiry_refreshed = False
            self.daily_pnl_pts = 0.0
            self.daily_trades = 0

    def _prev_day_hilo(self, candles):
        today = datetime.date.today()
        days = {}
        for c in candles:
            t = c.get("time")
            if t is None:
                continue
            if getattr(t, "tzinfo", None) is not None:
                t = t.replace(tzinfo=None)
            d = t.date()
            if d >= today:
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

    def resolve_target(self, candles, sig):
        side = sig["side"]
        trig_idx = sig["trig_idx"]
        entry = sig["entry_spot"]
        sl_spot = sig.get("sl_spot")
        if structural_target is not None:
            pdh, pdl = self._prev_day_hilo(candles)
            tgt, src = structural_target(
                candles,
                side,
                entry,
                pdh=pdh,
                pdl=pdl,
                min_dist=MIN_TARGET_PTS,
                lookback=SWING_LOOKBACK * 2,
                sl_spot=sl_spot,
                min_rr=MIN_RR,
                strength=SWING_STRENGTH,
            )
            if tgt is not None:
                # Optional ML score for logging only
                if self.target_model is not None:
                    conf = self.target_model.score_target(
                        {"side": side, "entry": entry, "target": tgt, "src": src}
                    )
                    if conf is not None:
                        log.info("ML target confidence=%.2f src=%s", conf, src)
                return round(float(tgt), 2), src
            # fall through to swing fallback

        # Fallback: nearest swing still beyond entry with min_dist + R:R
        if side == "CE":
            sw = find_swing_high(candles, trig_idx, SWING_LOOKBACK, SWING_STRENGTH)
            if sw is not None and sw >= entry + MIN_TARGET_PTS:
                if sl_spot is None:
                    return round(sw, 2), "SWING"
                risk = entry - sl_spot
                if risk > 0 and (sw - entry) / risk >= MIN_RR:
                    return round(sw, 2), "SWING"
        else:
            sw = find_swing_low(candles, trig_idx, SWING_LOOKBACK, SWING_STRENGTH)
            if sw is not None and sw <= entry - MIN_TARGET_PTS:
                if sl_spot is None:
                    return round(sw, 2), "SWING"
                risk = sl_spot - entry
                if risk > 0 and (entry - sw) / risk >= MIN_RR:
                    return round(sw, 2), "SWING"
        return None, None

    def _exit_ltp(self, sec_id, candle):
        ltp = self.option_ltp(sec_id)
        if ltp and ltp > 0:
            return ltp
        ltp = get_option_ltp(sec_id)
        if ltp and ltp > 0:
            return ltp
        spot_now = candle["close"]
        spot_entry = self.trade.entry_spot or spot_now
        spot_move = spot_now - spot_entry
        if self.trade.side == "PE":
            spot_move = -spot_move
        est = self.trade.entry_opt + (spot_move * 0.5)
        log.info(
            "exit LTP estimated from spot: entry_opt=%.1f spot_move=%+.1f est=%.1f",
            self.trade.entry_opt,
            spot_now - spot_entry,
            est,
        )
        return max(est, 0.05)

    def spot_ltp(self):
        return self.feed.get_spot(SYMBOL) if self.feed else None

    def option_ltp(self, sec_id):
        return self.feed.get_ltp(sec_id) if self.feed else None

    def _seed_history(self):
        hist = fetch_historical_candles(SYMBOL, days_back=3)
        if not hist:
            log.warning("no backfill — engine will warm up live (first ~100 min)")
            return
        now_bucket = self.cb._bucket(datetime.datetime.now())
        seeded = 0
        for c in hist:
            t = c.get("time")
            if t is not None:
                if getattr(t, "tzinfo", None) is not None:
                    t = t.replace(tzinfo=None)
                    c = {**c, "time": t}
                if t >= now_bucket:
                    continue
            self.cb.candles.append(c)
            seeded += 1
        self._backfilled = True
        log.info("seeded %d candles | history warm", seeded)

    def _on_ws_tick(self, sid: str, price: float):
        """Event-driven: fires on every WS tick — builds candle when WS is primary."""
        if not self._use_ws:
            return
        # If we were in poll fallback but ticks resumed, reclaim WS-primary
        if self._ws_poll_fallback and self.feed and self.feed.is_connected():
            self._ws_poll_fallback = False
            if self.feed:
                self.feed.mark_session_ok()
        if self._ws_poll_fallback:
            # REST poll owns candle building during disconnect; still cache LTP via feed
            return
        if not self._market_open():
            return
        spot_sid = str(INDEX_SECURITY.get(SYMBOL, "") or "")
        if str(sid) != spot_sid:
            return
        now = datetime.datetime.now()
        closed = self.cb.push(price, now)
        if closed:
            try:
                self.on_candle_close(closed)
            except Exception as e:
                log.error("on_candle_close error: %s", e, exc_info=True)

    def stop(self):
        self._stop.set()
        if self.feed:
            try:
                self.feed.stop()
            except Exception:
                pass

    def _market_open(self):
        return MARKET_OPEN <= datetime.datetime.now().time() <= MARKET_CLOSE

    def _force_close(self):
        alt = os.path.join(BASE_DIR, "ml", "dragon", "data", "force_close.flag")
        return os.path.exists(FORCE_CLOSE_FLAG) or os.path.exists(alt)

    def _clear_force_close_flag(self):
        try:
            if os.path.exists(FORCE_CLOSE_FLAG):
                os.remove(FORCE_CLOSE_FLAG)
                log.info("Cleared force-close flag")
        except Exception as e:
            log.warning("Could not clear force-close flag: %s", e)

    def _close_trade(self, candle, reason):
        opt = self._exit_ltp(self.trade.sec_id, candle)
        place_order(self.trade.sec_id, self.trade.qty, "SELL", opt)
        sec_id = self.trade.sec_id
        entry_spot = self.trade.entry_spot
        side = self.trade.side
        self.trade.close(opt, reason)
        if candle and entry_spot:
            move = candle["close"] - entry_spot
            if side == "PE":
                move = -move
            self.daily_pnl_pts = getattr(self, "daily_pnl_pts", 0.0) + float(move)
            self.daily_trades = getattr(self, "daily_trades", 0) + 1
        if self.feed and sec_id:
            try:
                self.feed.unsubscribe(sec_id)
            except Exception:
                pass
        if reason.startswith("FORCE_CLOSE"):
            self._clear_force_close_flag()

    def on_candle_close(self, candle):
        with self._candle_lock:
            self._on_candle_close_locked(candle)

    def _on_candle_close_locked(self, candle):
        self._ensure_session()
        candles = self.cb.candles
        n = len(candles)
        log.info(
            "CANDLE %s O=%.2f H=%.2f L=%.2f C=%.2f",
            candle["time"].strftime("%H:%M") if candle.get("time") else "?",
            candle["open"],
            candle["high"],
            candle["low"],
            candle["close"],
        )
        if n < WARMUP_CANDLES:
            log.info("  warmup %d/%d", n, WARMUP_CANDLES)
            return

        now_t = datetime.datetime.now().time()

        if now_t >= FORCE_EXIT_TIME or self._force_close():
            if self.trade.active:
                self._close_trade(candle, "FORCE_CLOSE_3:20")
            return

        if self.trade.active:
            reason = check_exit(self.trade.side, candle, self.trade.sl_spot)
            if reason:
                self._close_trade(candle, reason)
                return

            if self.trade.target_spot is not None:
                if self.trade.side == "CE" and candle["high"] >= self.trade.target_spot:
                    self._close_trade(candle, "TARGET_HIT")
                    return
                if self.trade.side == "PE" and candle["low"] <= self.trade.target_spot:
                    self._close_trade(candle, "TARGET_HIT")
                    return

            # Mark-to-market status while open
            ltp = self.option_ltp(self.trade.sec_id) or get_option_ltp(self.trade.sec_id)
            if ltp:
                self.trade.update_mark(ltp)
            return  # one trade at a time — no new entries

        if now_t < FIRST_ENTRY_TIME:
            return
        if now_t >= LAST_ENTRY_TIME:
            return

        if getattr(self, "daily_trades", 0) >= MAX_TRADES_PER_DAY:
            log.info("  daily trade cap reached (%s)", MAX_TRADES_PER_DAY)
            return
        if getattr(self, "daily_pnl_pts", 0.0) <= -abs(MAX_DAILY_LOSS_PTS):
            log.info("  daily loss halt (%.1f pts)", self.daily_pnl_pts)
            return

        # Only scan FVGs from today's session (09:15 onwards)
        today = datetime.date.today()
        sess_idx = next(
            (
                i
                for i, c in enumerate(candles)
                if c.get("time") and c["time"].date() == today
            ),
            0,
        )
        sig = detect_ifvg_signal(candles, self.consumed_zones, session_start_idx=sess_idx)
        if not sig:
            return
        gap = abs(float(sig["ifvg_high"]) - float(sig["ifvg_low"]))
        if gap < MIN_GAP_PTS:
            log.info("  skip tiny FVG gap=%.1f < %.1f", gap, MIN_GAP_PTS)
            return
        c2 = candles[sig["mid_idx"]]
        c2_body = abs(c2["close"] - c2["open"])
        if c2_body < MIN_C2_BODY_PTS:
            log.info("  skip weak C2 body=%.1f < %.1f", c2_body, MIN_C2_BODY_PTS)
            return

        target, target_src = self.resolve_target(candles, sig)
        if target is None:
            log.info("  %s setup found but no structural target — skipped", sig["side"])
            return
        sig["target_spot"] = target
        sig["target_src"] = target_src

        spot = self.spot_ltp() or candle["close"]
        strike = atm_strike(spot, SYMBOL)

        if datetime.datetime.now().time() >= datetime.time(14, 0) and not self._expiry_refreshed:
            self._cached_expiry = nearest_expiry()
            self._expiry_refreshed = True
            log.info("Expiry refreshed: %s", self._cached_expiry)

        expiry = self._cached_expiry
        if not expiry:
            log.warning("no expiry available — skip")
            return

        sec_id = option_security_id(SYMBOL, strike, sig["side"], expiry)
        if not sec_id:
            log.warning("no sec_id for %s%s — skip", strike, sig["side"])
            return

        if self.feed:
            self.feed.subscribe(sec_id)

        opt_ltp = self.option_ltp(sec_id) or get_option_ltp(sec_id)
        if not opt_ltp:
            time.sleep(1)
            opt_ltp = get_option_ltp(sec_id)
        if not opt_ltp:
            log.warning("no option LTP yet (WS warming) — skip")
            if self.feed:
                self.feed.unsubscribe(sec_id)
            return

        # Size from dashboard capital (falls back to 1 lot)
        strategy_key = f"IFVG_{SYMBOL}"
        qty = calc_lots_from_capital(strategy_key, opt_ltp, LOT_QTY)
        if args.qty:
            qty = LOT_SIZE

        log.info(
            "SIGNAL %s | spot=%.2f strike=%s SL_spot=%.2f (mid-FVG) target=%s (%s) qty=%s",
            sig["side"],
            spot,
            strike,
            sig["sl_spot"],
            sig["target_spot"],
            target_src,
            qty,
        )
        order_result = place_order(sec_id, qty, "BUY", opt_ltp)
        if isinstance(order_result, dict) and order_result.get("status") == "failure":
            log.error(
                "Order REJECTED by Dhan: %s — trade NOT opened",
                order_result.get("remarks"),
            )
            if self.feed:
                self.feed.unsubscribe(sec_id)
            return

        self.trade.open(sig, sec_id, strike, opt_ltp, expiry=expiry, qty=qty)
        self.last_trade_side = sig["side"]
        self.consumed_zones.add(sig["zone_key"])

    def run(self):
        log.info("IFVG polling started (ws_primary=%s)...", self._use_ws)
        while not self._stop.is_set():
            try:
                self._ensure_session()
                if not self._market_open():
                    time.sleep(30)
                    continue
                now_t = datetime.datetime.now().time()

                if self.trade.active and (
                    now_t >= FORCE_EXIT_TIME or self._force_close()
                ):
                    candle = self.cb.candles[-1] if self.cb.candles else None
                    if candle:
                        self._close_trade(candle, "FORCE_CLOSE_3:20")

                # Candle source:
                #  - poll-only mode, OR
                #  - WS preferred but currently unhealthy → temporary REST fallback
                # When WS healthy, ticks build candles; loop only refreshes marks.
                use_rest_candles = (not self._use_ws) or (
                    self._use_ws and not self._ws_healthy()
                )
                if use_rest_candles:
                    ltp = get_spot_ltp(SYMBOL)
                    if ltp:
                        closed = self.cb.push(ltp, datetime.datetime.now())
                        if closed:
                            self.on_candle_close(closed)
                else:
                    if self.trade.active:
                        ltp = self.option_ltp(self.trade.sec_id) or get_option_ltp(
                            self.trade.sec_id
                        )
                        if ltp:
                            self.trade.update_mark(ltp)

                time.sleep(5)
            except Exception as e:
                log.error("loop error: %s", e, exc_info=True)
                time.sleep(10)
        log.info("IFVG Engine stopped.")


if __name__ == "__main__":
    if not PAPER and not LIVE_TRADING_ENABLED:
        log.warning(
            "Live mode via --live without I_UNDERSTAND_LIVE_TRADING=1 "
            "(allowed because systemd/CLI requested --live)"
        )
    engine = IFVGEngine()

    def _term(sig, frame):
        log.info("SIGTERM — shutting down IFVG engine")
        engine.stop()

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    engine.run()
