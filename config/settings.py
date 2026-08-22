"""Runtime settings — override via environment variables."""
from __future__ import annotations

import os

DHAN_CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "")
DHAN_ACCESS_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "")
DASHBOARD_CAPITAL_URL = os.getenv(
    "DASHBOARD_CAPITAL_URL", "http://localhost:8000/api/capital"
)
DEFAULT_CAPITAL_FALLBACK = float(os.getenv("DEFAULT_CAPITAL_FALLBACK", "50000"))

# Paper is the default. Live orders require BOTH --live AND this flag.
LIVE_TRADING_ENABLED = os.getenv("I_UNDERSTAND_LIVE_TRADING", "").strip() == "1"
PAPER_ONLY = os.getenv("PAPER_ONLY", "1").strip() not in {"0", "false", "False"}

# NSE lot sizes change; override when the exchange updates them.
NIFTY_LOT_SIZE = int(os.getenv("NIFTY_LOT_SIZE", "75"))
BANKNIFTY_LOT_SIZE = int(os.getenv("BANKNIFTY_LOT_SIZE", "30"))

# Daily risk halt (index points, per symbol). 0 = disabled.
MAX_DAILY_LOSS_PTS = float(os.getenv("MAX_DAILY_LOSS_PTS", "80"))
MAX_TRADES_PER_DAY = int(os.getenv("MAX_TRADES_PER_DAY", "3"))

# Conservative round-trip friction in index points (brokerage + slippage).
NIFTY_COST_PTS = float(os.getenv("NIFTY_COST_PTS", "6"))
BANKNIFTY_COST_PTS = float(os.getenv("BANKNIFTY_COST_PTS", "12"))

# Strategy filters (aligned with backtest.analyze defaults).
IFVG_MIN_RR = float(os.getenv("IFVG_MIN_RR", "1.5"))
IFVG_MIN_TARGET_PTS = float(os.getenv("IFVG_MIN_TARGET_PTS", "25"))
IFVG_MIN_GAP_PTS = float(os.getenv("IFVG_MIN_GAP_PTS", "40"))
IFVG_MIN_C2_BODY_PTS = float(os.getenv("IFVG_MIN_C2_BODY_PTS", "15"))
IFVG_FIRST_ENTRY = os.getenv("IFVG_FIRST_ENTRY", "09:45")
IFVG_LAST_ENTRY = os.getenv("IFVG_LAST_ENTRY", "13:30")
