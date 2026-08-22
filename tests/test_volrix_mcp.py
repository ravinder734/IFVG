"""
Volrix MCP unit tests.

Always-on:
  - research window is 2025-01-01 → today
  - payload normalization
  - live ping: gateway requires OAuth (401)

Live fetch (VOLRIX_ACCESS_TOKEN required):
  BANKNIFTY + NIFTY from Jan 2025 through today via the `data` tool.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest.volrix_client import (
    RESEARCH_START,
    VolrixAuthError,
    VolrixClient,
    api_health,
    clip_window,
    gateway_auth_required,
    month_chunks,
    normalize_volrix_candles,
    research_end,
    research_window,
)

HAS_TOKEN = bool(os.getenv("VOLRIX_ACCESS_TOKEN", "").strip())


class TestResearchWindow(unittest.TestCase):
    def test_jan_2025_through_today(self):
        start, end = research_window()
        self.assertEqual(start, dt.date(2025, 1, 1))
        self.assertEqual(start, RESEARCH_START)
        self.assertEqual(end, dt.date.today())
        self.assertGreaterEqual(end, dt.date(2026, 8, 22))
        self.assertLess(start, end)

    def test_month_chunks_cover_full_span(self):
        chunks = month_chunks(dt.date(2025, 1, 1), dt.date(2026, 8, 22))
        self.assertEqual(chunks[0][0], dt.date(2025, 1, 1))
        self.assertEqual(chunks[0][1], dt.date(2025, 1, 31))
        self.assertEqual(chunks[-1][0], dt.date(2026, 8, 1))
        self.assertEqual(chunks[-1][1], dt.date(2026, 8, 22))
        # 12 months in 2025 + 8 in 2026
        self.assertEqual(len(chunks), 20)


class TestNormalizeVolrixPayload(unittest.TestCase):
    def test_list_of_ohlc_rows(self):
        payload = [
            {
                "datetime": "2025-01-02 09:15:00",
                "open": 48000,
                "high": 48050,
                "low": 47980,
                "close": 48020,
                "symbol": "BANKNIFTY",
            }
        ]
        candles = normalize_volrix_candles(payload, symbol="BANKNIFTY")
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0]["open"], 48000)
        self.assertEqual(candles[0]["time"].date(), dt.date(2025, 1, 2))

    def test_nested_candles_key(self):
        payload = {
            "data": {
                "candles": [
                    {
                        "timestamp": "2025-06-10T09:20:00",
                        "o": 25000,
                        "h": 25010,
                        "l": 24990,
                        "c": 25005,
                    }
                ]
            }
        }
        candles = normalize_volrix_candles(payload, symbol="NIFTY")
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0]["close"], 25005)

    def test_clip_available_duration(self):
        lo, hi = clip_window(
            {"start": "2025-06-01", "end": "2026-08-01"},
            dt.date(2025, 1, 1),
            dt.date(2026, 8, 22),
        )
        self.assertEqual(lo, dt.date(2025, 6, 1))
        self.assertEqual(hi, dt.date(2026, 8, 1))


class TestVolrixGatewayLive(unittest.TestCase):
    def test_api_health(self):
        body = api_health()
        self.assertTrue(body.get("status") or body.get("data"))

    def test_mcp_requires_oauth(self):
        info = gateway_auth_required()
        self.assertEqual(info["status_code"], 401)
        body = info["body"]
        text = json.dumps(body).lower()
        self.assertTrue(
            "authorization" in text or "unauthorized" in text,
            msg=body,
        )


@unittest.skipUnless(HAS_TOKEN, "VOLRIX_ACCESS_TOKEN not set — connect Volrix MCP in Cursor, then export the token")
class TestVolrixFetchJan2025ToToday(unittest.TestCase):
    """Full-history fetch. Run:
    VOLRIX_ACCESS_TOKEN=... python -m unittest tests.test_volrix_mcp.TestVolrixFetchJan2025ToToday -v
    """

    @classmethod
    def setUpClass(cls):
        cls.client = VolrixClient()
        cls.start, cls.end = research_window()

    def _fetch(self, symbol: str):
        avail = {}
        start, end = self.start, self.end
        try:
            avail = self.client.available_duration(symbol)
            start, end = clip_window(avail, start, end)
        except Exception:
            pass
        candles = self.client.fetch_range_chunked(
            symbol, start, end, timeframe="5m", segment="spot", chunk_days=31
        )
        return avail, start, end, candles

    def test_banknifty_history(self):
        avail, start, end, candles = self._fetch("BANKNIFTY")
        self.assertGreater(len(candles), 0, msg=f"no BANKNIFTY bars avail={avail}")
        self.assertGreaterEqual(candles[0]["time"].date(), dt.date(2025, 1, 1))
        self.assertLessEqual(candles[-1]["time"].date(), dt.date.today())
        self.assertGreaterEqual(candles[0]["high"], candles[0]["low"])

    def test_nifty_history(self):
        avail, start, end, candles = self._fetch("NIFTY")
        self.assertGreater(len(candles), 0, msg=f"no NIFTY bars avail={avail}")
        self.assertGreaterEqual(candles[0]["time"].date(), dt.date(2025, 1, 1))
        self.assertLessEqual(candles[-1]["time"].date(), dt.date.today())


class TestVolrixClientAuthError(unittest.TestCase):
    def test_initialize_without_token_raises(self):
        client = VolrixClient(access_token="")
        with self.assertRaises(VolrixAuthError):
            client.initialize()


if __name__ == "__main__":
    unittest.main(verbosity=2)
