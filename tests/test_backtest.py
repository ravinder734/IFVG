"""Offline tests for Volrix loaders and the IFVG bar replay."""
from __future__ import annotations

import datetime
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest.loaders import load_csv, resample_ohlc, row_to_candle
from backtest.metrics import summarize
from backtest.simulator import BacktestConfig, run_backtest


def _c(o, h, l, c, minute=0, day=None):
    d = day or datetime.date(2024, 1, 15)
    t = datetime.datetime.combine(d, datetime.time(9, 15)) + datetime.timedelta(
        minutes=minute
    )
    return {"time": t, "open": float(o), "high": float(h), "low": float(l), "close": float(c)}


class TestVolrixLoader(unittest.TestCase):
    def test_sample_csv(self):
        path = os.path.join(ROOT, "data", "samples", "volrix_banknifty_sample.csv")
        rows = load_csv(path, symbol="BANKNIFTY")
        self.assertGreaterEqual(len(rows), 5)
        self.assertEqual(rows[0]["time"].hour, 9)
        self.assertGreater(rows[0]["high"], rows[0]["low"])

    def test_date_time_columns(self):
        c = row_to_candle(
            {"Date": "15-01-2024", "Time": "09:20:00", "Open": "1", "High": "2", "Low": "0.5", "Close": "1.5"}
        )
        self.assertIsNotNone(c)
        self.assertEqual(c["time"], datetime.datetime(2024, 1, 15, 9, 20))

    def test_resample_1m_to_5m(self):
        bars = [_c(100 + i, 101 + i, 99, 100 + i, i) for i in range(5)]
        out = resample_ohlc(bars, 5)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["open"], 100)
        self.assertEqual(out[0]["close"], 104)


class TestSimulator(unittest.TestCase):
    def test_ce_target_then_metrics(self):
        day = datetime.date(2024, 1, 16)
        candles = []
        # previous day for PDH
        prev = datetime.date(2024, 1, 15)
        for i in range(10):
            candles.append(_c(100, 180, 99, 100, i * 5, prev))  # PDH 180
        # warmup + setup on day
        for i in range(20):
            candles.append(_c(110, 111, 109, 110, i * 5, day))
        # BearFVG: C1 low 130, C3 high 120
        base = 20 * 5
        candles.append(_c(131, 132, 130, 130.5, base, day))
        candles.append(_c(129, 129.5, 122, 123, base + 5, day))  # C2 body top 129
        candles.append(_c(119, 120, 118, 119, base + 10, day))
        candles.append(_c(125, 131, 124, 130, base + 15, day))  # green close above 129 → CE
        # next bar hits target (PDH 180) without tagging SL (C2 body low 123)
        candles.append(_c(131, 181, 130, 175, base + 20, day))

        cfg = BacktestConfig(
            symbol="BANKNIFTY",
            min_rr=1.0,
            min_target_pts=20,
            min_gap_pts=5,
            min_c2_body_pts=0,
            last_entry=datetime.time(15, 0),
            cost_pts=0.0,
            warmup=15,
            lot_size=30,
        )
        res = run_backtest(candles, cfg)
        self.assertGreaterEqual(len(res.trades), 1)
        self.assertEqual(res.trades[0].side, "CE")
        self.assertTrue(res.trades[0].pts > 0)
        stats = summarize(res.trades)
        self.assertGreater(stats["net_pts"], 0)

    def test_same_bar_sl_beats_target(self):
        day = datetime.date(2024, 1, 16)
        prev = datetime.date(2024, 1, 15)
        candles = [_c(100, 180, 99, 100, i * 5, prev) for i in range(8)]
        for i in range(20):
            candles.append(_c(110, 111, 109, 110, i * 5, day))
        base = 20 * 5
        candles.append(_c(131, 132, 130, 130.5, base, day))
        candles.append(_c(129, 129.5, 122, 123, base + 5, day))
        candles.append(_c(119, 120, 118, 119, base + 10, day))
        candles.append(_c(125, 131, 124, 130, base + 15, day))
        # wick hits both SL 123 and target 180
        candles.append(_c(130, 181, 120, 125, base + 20, day))
        cfg = BacktestConfig(
            min_rr=1.0,
            min_target_pts=20,
            min_gap_pts=5,
            min_c2_body_pts=0,
            last_entry=datetime.time(15, 0),
            cost_pts=0.0,
            warmup=15,
        )
        res = run_backtest(candles, cfg)
        self.assertEqual(res.trades[0].reason, "SL_SAME_BAR")


if __name__ == "__main__":
    unittest.main(verbosity=2)
