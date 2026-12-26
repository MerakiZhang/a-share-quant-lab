"""架构层单元测试：schema加载 / 因子合成 / 金融股处理 / 组合成本。"""
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.schema import load_pool, load_rule, load_costs, load_portfolios  # noqa: E402
from core.factors import composite, fin_mask, neutral_rank  # noqa: E402
from core.pipeline import latest_report_date  # noqa: E402
from datetime import date  # noqa: E402


class TestSchema(unittest.TestCase):
    def test_load_pool(self):
        p = load_pool("lm300500")
        self.assertEqual(p.universe["indices"], ["000300", "000905"])

    def test_load_rule_types(self):
        r = load_rule("lm_value_v2")
        self.assertAlmostEqual(sum(r.factors.values()), 1.0)
        self.assertIsInstance(r.filters["min_amount"], float)  # YAML科学计数法必须为float
        self.assertIn("pe_ttm", r.lower_better)

    def test_costs(self):
        c = load_costs("smallcap")
        self.assertEqual(c.slippage, 0.003)
        self.assertEqual(c.volume_limit_pct, 0.10)

    def test_portfolios(self):
        ps = load_portfolios()
        self.assertGreaterEqual(len(ps), 2)
        self.assertTrue(all(p.pool and p.rule for p in ps))


class TestFactors(unittest.TestCase):
    def _cs(self):
        return pd.DataFrame({
            "industry": ["银行Ⅱ", "电网设备", "电网设备", "电网设备", " solo"],
            "cash_quality_ttm": [5.0, 1, 2, 3, 100],
            "pb": [0.5, 1.0, 1.5, 2.0, 0.8],
            "pe_ttm": [5.0, 10, 15, 20, 8],
        })

    def test_fin_mask(self):
        m = fin_mask(self._cs()["industry"])
        self.assertTrue(m.iloc[0])
        self.assertFalse(m.iloc[1])

    def test_renorm_financial_no_cash(self):
        cs = self._cs()
        factors = {"cash_quality_ttm": 0.4, "pb": 0.35, "pe_ttm": 0.25}
        s = composite(cs, factors, ["pb", "pe_ttm"], financials="renorm")
        self.assertTrue(s.notna().all())
        # 银行股得分应等于仅用pb/pe（重归一）的手工计算
        bank = cs.iloc[[0]]
        manual = composite(bank, {"pb": 0.35, "pe_ttm": 0.25}, ["pb", "pe_ttm"])
        self.assertAlmostEqual(s.iloc[0] / 1.0, manual.iloc[0] / 0.6, places=6)

    def test_shrink_single_stock_industry(self):
        cs = self._cs()
        plain = neutral_rank(cs, "cash_quality_ttm", "plain")
        shrink = neutral_rank(cs, "cash_quality_ttm", "shrink")
        self.assertAlmostEqual(plain.iloc[4], 0.0)
        self.assertGreater(shrink.iloc[4], 0.3)


class TestPIT(unittest.TestCase):
    def test_latest_report_tiebreak(self):
        self.assertEqual(latest_report_date(date(2026, 5, 1)), "20260331")
        self.assertEqual(latest_report_date(date(2026, 12, 20)), "20260930")


class TestConfigValidation(unittest.TestCase):
    def test_unknown_key_rejected(self):
        from core import schema
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "rules"
            d.mkdir()
            (d / "bad.yaml").write_text("id: bad\nfactorz: {pb: 1.0}\n", encoding="utf-8")
            (d / "badfilter.yaml").write_text(
                "id: bad2\nfactors: {pb: 1.0}\nfilters: {min_prcie: 3.0}\n", encoding="utf-8")
            with unittest.mock.patch.object(schema, "CONFIG", Path(tmp)):
                with self.assertRaises(ValueError):
                    schema.load_rule("bad")
                with self.assertRaises(ValueError):
                    schema.load_rule("badfilter")


class TestPortfolioRuleGuard(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "rules").mkdir()
        (self.dir / "rules" / "r_retired.yaml").write_text("id: r_retired\nstatus: retired\n", encoding="utf-8")
        (self.dir / "rules" / "r_ok.yaml").write_text("id: r_ok\nstatus: paper\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_retired_or_missing_rule_rejected(self):
        from core import schema
        with unittest.mock.patch.object(schema, "CONFIG", self.dir):
            (self.dir / "portfolios.yaml").write_text(
                "- id: p1\n  pool: lm300500\n  rule: r_retired\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                schema.load_portfolios()
            (self.dir / "portfolios.yaml").write_text(
                "- id: p1\n  pool: lm300500\n  rule: r_missing\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                schema.load_portfolios()
            (self.dir / "portfolios.yaml").write_text(
                "- id: p1\n  pool: lm300500\n  rule: r_ok\n", encoding="utf-8")
            self.assertEqual(len(schema.load_portfolios()), 1)


if __name__ == "__main__":
    unittest.main()