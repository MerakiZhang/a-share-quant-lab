"""核心逻辑单元测试（stdlib unittest，无额外依赖）。

运行：~/.local/share/venvs/quant/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "research"))
sys.path.insert(0, str(ROOT / "screener"))

from build_history import avail_date  # noqa: E402
from screen_v2 import latest_report_date  # noqa: E402
from validate_v3 import neutral_rank, neutral_rank_plain  # noqa: E402
import paper  # noqa: E402
from v2_config import PAPER_CASH  # noqa: E402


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
        return pd.DataFrame({
            "industry": ["solo", "big", "big", "big", "big"],
            "x": [100.0, 1, 2, 3, 4],
        })

    def test_plain_zeroes_single_stock_industry(self):
        cs = self._cs()
        r = neutral_rank_plain(cs, "x")
        self.assertAlmostEqual(r.iloc[0], 0.0)

    def test_shrink_not_zero(self):
        cs = self._cs()
        r = neutral_rank(cs, "x", shrink_k=5)
        self.assertNotAlmostEqual(r.iloc[0], 0.0)
        self.assertGreater(r.iloc[0], 0.3)  # 极高值应保留大部分全局排名信息


class TestPaper(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_state, self._orig_out = paper.STATE_FILE, paper.OUTPUT_DIR
        paper.STATE_FILE = Path(self._tmp.name) / "state.json"
        paper.OUTPUT_DIR = Path(self._tmp.name) / "out"

    def tearDown(self):
        paper.STATE_FILE, paper.OUTPUT_DIR = self._orig_state, self._orig_out
        self._tmp.cleanup()

    def test_buy_cost_arithmetic(self):
        state = {"created": "test", "portfolios": {"v2": paper._new_portfolio()}}
        targets = {"v2": {"600000": 1.0}}
        paper.do_rebalance(state, targets, {"600000": 10.0}, today=date(2026, 1, 5))
        pf = state["portfolios"]["v2"]
        sh = pf["holdings"]["600000"]
        self.assertEqual(sh % 100, 0)
        outlay = sh * 10.0 * 1.001
        comm = max(outlay * 0.00025, 5.0)
        transfer = outlay * 0.00001
        self.assertAlmostEqual(pf["cash"], PAPER_CASH - outlay - comm - transfer, places=2)

    def test_limit_up_detection(self):
        # 600000 主板10%：昨收10.00 -> 涨停11.00
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            orig = paper.RESEARCH_DATA
            try:
                paper.RESEARCH_DATA = Path(td)
                (Path(td) / "hist_raw").mkdir()
                pd.DataFrame({"日期": pd.to_datetime(["2026-12-17", "2026-12-18"]),
                              "收盘": [9.5, 10.0]}).to_parquet(Path(td) / "hist_raw" / "600000.parquet")
                blocked = paper.limit_up_codes({"600000"}, {"600000": 11.0})
                self.assertIn("600000", blocked)
                not_blocked = paper.limit_up_codes({"600000"}, {"600000": 10.99})
                self.assertNotIn("600000", not_blocked)
            finally:
                paper.RESEARCH_DATA = orig

    def test_non_rebalance_month(self):
        state = {"created": "test", "portfolios": {"v2": paper._new_portfolio(), "v3": paper._new_portfolio()}}
        ok, _ = paper.rebalance_status(state, today=date(2026, 12, 20))
        self.assertFalse(ok)


class TestTaxFormula(unittest.TestCase):
    def test_factor_below_one(self):
        close_ex, dps = 10.0, 0.5
        f = (close_ex + 0.9 * dps) / (close_ex + dps)
        self.assertLess(f, 1.0)
        self.assertGreater(f, 0.9)


if __name__ == "__main__":
    unittest.main()