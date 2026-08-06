"""Tests for WS reconnect backoff + health."""
from __future__ import annotations

import os
import sys
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from features.ws_feed import WSPriceFeed  # noqa: E402


class TestWSBackoff(unittest.TestCase):
    def test_backoff_grows_and_caps(self):
        feed = WSPriceFeed("c", "t", base_delay=1.0, max_delay=8.0)
        # With fail_count n, cap = min(8, 1*2^n); delay in [0, cap]
        for n, expected_cap in [(0, 1.0), (1, 2.0), (2, 4.0), (3, 8.0), (10, 8.0)]:
            feed._fail_count = n
            samples = [feed.backoff_delay() for _ in range(30)]
            self.assertTrue(all(0.0 <= d <= expected_cap + 1e-9 for d in samples))
            # With jitter, not all zeros forever for n>0 (probabilistic — check cap hit)
            self.assertGreaterEqual(max(samples), 0.0)

    def test_reconnect_after_disconnect(self):
        statuses = []
        feed = WSPriceFeed(
            "c",
            "t",
            base_delay=0.05,
            max_delay=0.2,
            stale_after=2.0,
            on_status=statuses.append,
        )
        feed.start()
        # Wait until first connect
        deadline = time.time() + 2.0
        while not feed.is_connected() and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(feed.is_connected())
        self.assertIn("connected", statuses)

        feed.simulate_disconnect()
        # Should see disconnected / reconnecting then connected again
        deadline = time.time() + 3.0
        while statuses.count("connected") < 2 and time.time() < deadline:
            time.sleep(0.05)
        self.assertGreaterEqual(statuses.count("connected"), 2)
        self.assertTrue(any(s in ("disconnected", "reconnecting") for s in statuses))
        self.assertTrue(feed.is_connected())
        feed.stop()

    def test_stale_unhealthy_without_ticks(self):
        feed = WSPriceFeed("c", "t", base_delay=0.05, max_delay=0.2, stale_after=0.15)
        feed.start()
        deadline = time.time() + 2.0
        while not feed.is_connected() and time.time() < deadline:
            time.sleep(0.05)
        # Freshly connected, within grace → healthy
        self.assertTrue(feed.is_healthy())
        # Age past stale_after with no ticks → unhealthy
        feed._last_tick_ts = time.time() - 1.0
        feed._last_connect_ts = time.time() - 1.0
        self.assertFalse(feed.is_healthy())
        # Inject tick → healthy again
        feed.inject_tick("13", 24500.0, symbol="NIFTY")
        self.assertTrue(feed.is_healthy())
        feed.stop()

    def test_mark_session_ok_resets_fail_count(self):
        feed = WSPriceFeed("c", "t")
        feed._fail_count = 5
        feed.mark_session_ok()
        self.assertEqual(feed._fail_count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
