"""Runtime settings — override via environment variables."""
import os

DHAN_CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "")
DHAN_ACCESS_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "")
DASHBOARD_CAPITAL_URL = os.getenv(
    "DASHBOARD_CAPITAL_URL", "http://localhost:8000/api/capital"
)
DEFAULT_CAPITAL_FALLBACK = float(os.getenv("DEFAULT_CAPITAL_FALLBACK", "50000"))
