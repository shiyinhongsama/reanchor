import unittest
from types import SimpleNamespace

import numpy as np
import pandas as pd

from app.domain.sizing import SizingConfig
from replay import Account, size_for_lot, transfer
from simulate import simulate, summary


class Tests(unittest.TestCase):
    def test_lots(self):
        self.assertEqual(size_for_lot(.000099, .0001), 0)
        self.assertAlmostEqual(size_for_lot(.3, .1), .3)
        self.assertAlmostEqual(size_for_lot(.19, .1), .1)

    def test_rebalance(self):
        accounts = [Account(100) for _ in range(6)]
        accounts[0].cash += 60
        accounts[1].qty = 1
        accounts[1].basis = 10
        accounts[1].last = 50
        transfer(accounts, 300)
        self.assertAlmostEqual(sum(a.value for a in accounts[:3]), 300)
        self.assertAlmostEqual(sum(a.value for a in accounts), 1000)
        self.assertEqual(accounts[1].qty, 1)

    def test_roundtrip(self):
        a = Account(100)
        a.trade(-2, 10, .001, .002)
        a.trade(2, 8, .001, .002)
        self.assertAlmostEqual(a.cash, 104 - a.slip - a.fees)
        self.assertAlmostEqual(a.slip, .072)
        self.assertEqual(a.qty, 0)

    def test_stop_and_signal(self):
        a = Account(100)
        cfg = SizingConfig(vol_target=0)
        bar = SimpleNamespace(open=101, low=95, high=120, close=115)
        a.step(bar, .001, (1, False, False, 100, 2), (.1, .1, .003), cfg, 3, 0, False)
        self.assertEqual(a.stop.current, 94)
        self.assertAlmostEqual(a.funding, .8*115*.001)
        a.step(bar, 0, (-1, True, False, 115, 2), (.1, .1, .003), cfg, 3, 0, False)
        self.assertEqual(a.qty, 0)
        self.assertEqual(a.opened, 1)

    def test_gap_before_stop(self):
        a = Account(100)
        args = ((.01, .1, .003), SizingConfig(risk_frac=.1), 3, 0, False)
        a.step(SimpleNamespace(open=100, low=99, high=101, close=100), 0,
               (1, False, False, 100, 1), *args)
        a.step(SimpleNamespace(open=50, low=49, high=55, close=54), 0, None, *args)
        self.assertEqual(a.liquidations, 1)
        self.assertEqual(a.value, 0)

    def test_high_water_and_monthly_deposits(self):
        hist = pd.DataFrame(dict(ret=0., gross=0.), index=pd.date_range("2021-01-01", "2021-01-31"))
        hist.iloc[0, 0], hist.iloc[1, 0] = .25, -.2
        r = simulate(hist, 500, paths=8)
        np.testing.assert_allclose(r.end, 61000)
        np.testing.assert_allclose(r.dd, .2)
        np.testing.assert_allclose(r.months_under, 0)

    def test_cash_flows(self):
        hist = pd.DataFrame(dict(ret=0., gross=0.), index=pd.date_range("2021-01-01", "2021-12-31"))
        r = simulate(hist, 500, paths=16)
        np.testing.assert_allclose(r.end, 61000)
        np.testing.assert_allclose(r.dd, 0)
        self.assertEqual(summary(r, 500)["p100k"], 0)
        hist["ret"] = -.01
        r = simulate(hist, 1000, paths=4)
        self.assertTrue((r.end >= 1000).all())
        self.assertTrue((r.dd > .99).all())

    def test_exhaustion(self):
        hist = pd.DataFrame(dict(ret=0., gross=3.), index=pd.date_range("2021-01-01", "2021-12-31"))
        r = simulate(hist, 1000, paths=30, gap=.4)
        self.assertTrue(r.ruin.all())
        np.testing.assert_allclose(r.dd, 1)
        self.assertTrue((r.end < 120001).all())


if __name__ == "__main__":
    unittest.main()
