"""核心逻辑单元测试（新架构版）：PIT / 中性化 / 模拟盘成本 / 涨停 / 税因子。"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.pipeline import avail_date, latest_report_date  # noqa: E402
from core.factors import neutral_rank  # noqa: E402
from core import portfolio as P  # noqa: E402
from core.schema import CostProfile, PortfolioDef  # noqa: E402


class TestPIT(unittest.TestCase):
    def test_avail_dates(self):
        self.assertEqual(avail_date("20260331"), pd.Timestamp(2026, 5, 1))
        self.assertEqual(avail_date("20260630"), pd.Timestamp(2026, 9, 1))
        self.assertEqual(avail_date("20260930"), pd.Timestamp(2026, 11, 1))
        self.assertEqual(avail_date("20251231"), pd.Timestamp(2026, 5, 1))

    def test_latest_report(self):
        self.assertEqual(latest_report_date(date(2026, 12, 20)), "20260930")
        self.assertEqual(latest_report_date(date(2026, 5, 1)), "20260331")
        self.assertEqual(latest_report_date(date(2026, 8, 31)), "20260331")
        self.assertEqual(latest_report_date(date(2026, 9, 1)), "20260630")


class TestNeutralization(unittest.TestCase):
    def _cs(self):
        return pd.DataFrame({"industry": ["solo", "big", "big", "big", "big"],
                             "x": [100.0, 1, 2, 3, 4]})

    def test_plain_zeroes_single_stock_industry(self):
        self.assertAlmostEqual(neutral_rank(self._cs(), "x", "plain").iloc[0], 0.0)

    def test_shrink_not_zero(self):
        r = neutral_rank(self._cs(), "x", "shrink")
        self.assertGreater(r.iloc[0], 0.3)


class TestPaper(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = P.PORT_DIR
        P.PORT_DIR = Path(self._tmp.name)

    def tearDown(self):
        P.PORT_DIR = self._orig
        self._tmp.cleanup()

    def test_buy_cost_arithmetic(self):
        pdef = PortfolioDef(id="t1", pool="lm300500", rule="lm_value_v2", capital=1_000_000)
        state = P.init_state(pdef)
        cost = CostProfile()
        P.do_rebalance("t1", state, {"999999": 1.0}, {"999999": 10.0}, cost, today=date(2026, 1, 5))
        sh = state["holdings"]["999999"]
        self.assertEqual(sh % 100, 0)
        outlay = sh * 10.0 * 1.001
        comm = max(outlay * 0.00025, 5.0)
        transfer = outlay * 0.00001
        self.assertAlmostEqual(state["cash"], 1_000_000 - outlay - comm - transfer, places=2)

    def test_non_rebalance_month(self):
        pdef = PortfolioDef(id="t2", pool="lm300500", rule="lm_value_v2")
        state = P.init_state(pdef)
        ok, _ = P.rebalance_status(state, today=date(2026, 12, 20))
        self.assertFalse(ok)


class TestTaxFormula(unittest.TestCase):
    def test_factor_below_one(self):
        close_ex, dps = 10.0, 0.5
        f = (close_ex + 0.9 * dps) / (close_ex + dps)
        self.assertLess(f, 1.0)
        self.assertGreater(f, 0.9)


if __name__ == "__main__":
    unittest.main()