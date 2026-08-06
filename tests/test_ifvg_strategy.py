"""
Unit tests for IFVG + Body Break strategy core logic.
Runs fully offline — no broker / network required.
"""
from __future__ import annotations

import datetime
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DRAGON = os.path.join(ROOT, "ml", "dragon")
for p in (ROOT, DRAGON):
    if p not in sys.path:
        sys.path.insert(0, p)

from ifvg_target import (  # noqa: E402
    find_fvgs as tgt_find_fvgs,
    resolve_target,
    stop_loss_from_middle,
)
import dhan_client as dc  # noqa: E402

# Import strategy module after path setup
import dragon_ifvg_strategy as S  # noqa: E402


def _c(o, h, l, c, minute=0, day=None):
    """Helper to build a candle dict."""
    d = day or datetime.date.today()
    t = datetime.datetime.combine(d, datetime.time(9, 15)) + datetime.timedelta(
        minutes=minute
    )
    return {"time": t, "open": float(o), "high": float(h), "low": float(l), "close": float(c)}


class TestFVGDetection(unittest.TestCase):
    def test_bull_fvg_real_gap_up(self):
        # C1 high=100, C3 low=105 → BullFVG
        candles = [
            _c(99, 100, 98, 99.5, 0),
            _c(101, 104, 100.5, 103, 5),  # C2 impulse
            _c(105.5, 107, 105, 106, 10),
        ]
        fvgs = S.find_fvgs(candles)
        self.assertEqual(len(fvgs), 1)
        self.assertEqual(fvgs[0]["type"], "BullFVG")
        self.assertEqual(fvgs[0]["gap_low"], 100)
        self.assertEqual(fvgs[0]["gap_high"], 105)

    def test_bear_fvg_real_gap_down(self):
        # C1 low=110, C3 high=105 → BearFVG (C1.low > C3.high)
        candles = [
            _c(111, 112, 110, 110.5, 0),
            _c(109, 109.5, 106, 107, 5),
            _c(104, 105, 103, 104, 10),
        ]
        fvgs = S.find_fvgs(candles)
        self.assertEqual(len(fvgs), 1)
        self.assertEqual(fvgs[0]["type"], "BearFVG")
        self.assertEqual(fvgs[0]["gap_low"], 105)
        self.assertEqual(fvgs[0]["gap_high"], 110)

    def test_no_fvg_when_overlap(self):
        candles = [
            _c(100, 105, 99, 104, 0),
            _c(104, 106, 103, 105, 5),
            _c(105, 107, 104, 106, 10),  # overlaps C1
        ]
        self.assertEqual(S.find_fvgs(candles), [])


class TestSignalDetection(unittest.TestCase):
    def _bear_setup(self):
        """BearFVG then green body-break → CE."""
        today = datetime.date.today()
        return [
            _c(111, 112, 110, 110.5, 0, today),   # C1
            _c(109, 109.5, 106, 107, 5, today),   # C2 mid (bear body top=109)
            _c(104, 105, 103, 104, 10, today),    # C3 → BearFVG
            _c(104, 106, 103.5, 105, 15, today),  # C4 no break
            _c(106, 110, 105.5, 109.5, 20, today),  # C5 green closes above 109
        ]

    def test_ce_signal_on_body_break(self):
        candles = self._bear_setup()
        sig = S.detect_ifvg_signal(candles)
        self.assertIsNotNone(sig)
        self.assertEqual(sig["side"], "CE")
        self.assertEqual(sig["pattern"], "IFVG+BodyBreak")
        self.assertEqual(sig["sl_spot"], min(109, 107))  # C2 body low

    def test_consumed_zone_blocks_repeat(self):
        candles = self._bear_setup()
        sig = S.detect_ifvg_signal(candles)
        zones = {sig["zone_key"]}
        again = S.detect_ifvg_signal(candles, consumed_zones=zones)
        self.assertIsNone(again)

    def test_pe_signal_on_body_break(self):
        today = datetime.date.today()
        candles = [
            _c(99, 100, 98, 99.5, 0, today),      # C1
            _c(101, 104, 100.5, 103, 5, today),   # C2 bull (body bot=101)
            _c(105.5, 107, 105, 106, 10, today),  # C3 BullFVG
            _c(105, 106, 100.5, 100.8, 15, today),  # red closes below 101
        ]
        sig = S.detect_ifvg_signal(candles)
        self.assertIsNotNone(sig)
        self.assertEqual(sig["side"], "PE")
        self.assertEqual(sig["sl_spot"], max(101, 103))


class TestStopLoss(unittest.TestCase):
    def test_ce_sl_touch_inclusive(self):
        candle = _c(100, 101, 95, 96)
        self.assertEqual(S.check_exit("CE", candle, 95.0), "SL_MID_FVG_CANDLE")

    def test_ce_sl_not_hit(self):
        candle = _c(100, 101, 96, 97)
        self.assertIsNone(S.check_exit("CE", candle, 95.0))

    def test_pe_sl_touch_inclusive(self):
        candle = _c(100, 105, 99, 104)
        self.assertEqual(S.check_exit("PE", candle, 105.0), "SL_MID_FVG_CANDLE")

    def test_stop_loss_from_middle(self):
        mid = _c(110, 112, 108, 109)
        self.assertEqual(stop_loss_from_middle(mid, "CE"), 109)
        self.assertEqual(stop_loss_from_middle(mid, "PE"), 110)


class TestCandleBuilder(unittest.TestCase):
    def test_builds_5min_candles(self):
        cb = S.CandleBuilder(5)
        t0 = datetime.datetime(2026, 8, 6, 9, 15, 10)
        self.assertIsNone(cb.push(100, t0))
        self.assertIsNone(cb.push(102, t0 + datetime.timedelta(seconds=30)))
        closed = cb.push(101, t0 + datetime.timedelta(minutes=5))
        self.assertIsNotNone(closed)
        self.assertEqual(closed["open"], 100)
        self.assertEqual(closed["high"], 102)
        self.assertEqual(closed["low"], 100)
        self.assertEqual(closed["close"], 102)
        self.assertEqual(len(cb.candles), 1)

    def test_threadsafe_push(self):
        cb = S.CandleBuilder(5)
        t0 = datetime.datetime(2026, 8, 6, 9, 15, 0)
        for i in range(10):
            cb.push(100 + i, t0 + datetime.timedelta(seconds=i))
        self.assertEqual(len(cb.candles), 0)  # still same bucket


class TestSwingHelpers(unittest.TestCase):
    def test_swing_high_uses_strength(self):
        candles = []
        # flat then a clear pivot high
        for i, h in enumerate([10, 11, 12, 20, 12, 11, 10]):
            candles.append(_c(h, h, h - 1, h, i * 5))
        sw = S.find_swing_high(candles, len(candles), lookback=40, strength=2)
        self.assertEqual(sw, 20)


class TestStructuralTarget(unittest.TestCase):
    def test_resolve_target_ce_uses_pdh(self):
        candles = [_c(100 + i, 101 + i, 99 + i, 100.5 + i, i * 5) for i in range(30)]
        tgt, src = resolve_target(
            candles, "CE", entry=110.0, pdh=150.0, pdl=80.0, min_dist=5
        )
        self.assertIsNotNone(tgt)
        self.assertGreater(tgt, 110.0)

    def test_min_dist_filters(self):
        candles = [_c(100, 101, 99, 100, 0)]
        tgt, src = resolve_target(
            candles, "CE", entry=149.0, pdh=150.0, pdl=80.0, min_dist=5
        )
        # PDH only 1pt away — filtered by min_dist=5
        self.assertIsNone(tgt)


class TestCapitalSizing(unittest.TestCase):
    def test_calc_lots_fallback(self):
        with mock.patch.object(S, "get_available_capital", return_value=50000.0):
            qty = S.calc_lots_from_capital("IFVG_NIFTY", premium=100.0, lot_qty=75)
            # floor(50000 / (100*75)) = floor(6.66) = 6 → 450
            self.assertEqual(qty, 450)

    def test_calc_lots_min_one(self):
        with mock.patch.object(S, "get_available_capital", return_value=100.0):
            qty = S.calc_lots_from_capital("IFVG_NIFTY", premium=200.0, lot_qty=75)
            self.assertEqual(qty, 75)


class TestDhanClient(unittest.TestCase):
    def test_lot_and_atm(self):
        self.assertEqual(dc.get_lot_size("NIFTY"), 75)
        self.assertEqual(dc.get_atm_step("BANKNIFTY"), 100)

    def test_paper_order(self):
        dc.clear_paper_orders()
        r = dc.place_order("OPT1", 75, "BUY", ref_price=120.0, paper=True)
        self.assertEqual(r["status"], "success")
        self.assertTrue(r["paper"])
        self.assertEqual(len(dc.paper_orders()), 1)

    def test_option_security_id(self):
        sid = dc.option_security_id("NIFTY", 24500, "CE", "2026-08-07")
        self.assertIn("CE", sid)
        self.assertIsNone(dc.option_security_id("NIFTY", 24500, "CE", ""))


class TestTradeLifecycle(unittest.TestCase):
    def test_open_close_writes_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Redirect status/trade files into temp
            with mock.patch.object(S, "DATA_DIR", tmp), mock.patch.object(
                S, "STATUS_FILE", os.path.join(tmp, "status.json")
            ), mock.patch.object(
                S, "_trades_file", return_value=os.path.join(tmp, "trades.json")
            ):
                trade = S.Trade()
                sig = {
                    "side": "CE",
                    "ifvg_low": 100,
                    "ifvg_high": 105,
                    "sl_spot": 98,
                    "target_spot": 120,
                    "target_src": "BSL",
                    "entry_spot": 110,
                }
                trade.open(sig, "OPT1", 24500, 150.0, expiry="2026-08-07", qty=75)
                self.assertTrue(trade.active)
                trade.close(160.0, "TARGET_HIT")
                self.assertFalse(trade.active)
                with open(os.path.join(tmp, "trades.json")) as f:
                    rows = __import__("json").load(f)
                self.assertEqual(rows[0]["pnl"], 750.0)  # (160-150)*75


class TestSessionZoneReset(unittest.TestCase):
    def test_ensure_session_clears_zones(self):
        engine = S.IFVGEngine.__new__(S.IFVGEngine)
        engine.consumed_zones = {("1", "2", "CE")}
        engine._session_date = datetime.date.today() - datetime.timedelta(days=1)
        engine._expiry_refreshed = True
        engine._ensure_session()
        self.assertEqual(engine.consumed_zones, set())
        self.assertEqual(engine._session_date, datetime.date.today())
        self.assertFalse(engine._expiry_refreshed)


class TestAtmStrike(unittest.TestCase):
    def test_nifty_rounds_to_50(self):
        self.assertEqual(S.atm_strike(24523, "NIFTY"), 24500)
        self.assertEqual(S.atm_strike(24526, "NIFTY"), 24550)


if __name__ == "__main__":
    unittest.main(verbosity=2)
