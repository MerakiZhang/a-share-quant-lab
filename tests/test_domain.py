"""core/domain 口径单测。

本层是「口径唯一真源」，一旦改错会静默改变研究结论，因此除常规单测外，
额外用**历史公式锁定测试**：把 Phase 2 收敛前的各处内联写法原样写成断言，
确保合并后的实现与三套旧实现逐一等价，防止未来再次漂移。
"""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.domain.filters import apply_filters, apply_panel_filters, normalize_panel_columns  # noqa: E402
from core.domain.limits import is_limit_up, limit_pct, limit_up_closed  # noqa: E402
from core.domain.pit import avail_date, latest_report_date, ttm_value  # noqa: E402
from core.domain.valuation import float_market_cap  # noqa: E402


class TestPIT(unittest.TestCase):
    def test_avail_date(self):
        self.assertEqual(avail_date("20260331"), pd.Timestamp(2026, 5, 1))
        self.assertEqual(avail_date("20260630"), pd.Timestamp(2026, 9, 1))
        self.assertEqual(avail_date("20260930"), pd.Timestamp(2026, 11, 1))
        self.assertEqual(avail_date("20261231"), pd.Timestamp(2027, 5, 1))

    def test_latest_report_date_boundary(self):
        from datetime import date
        self.assertEqual(latest_report_date(date(2026, 5, 1)), "20260331")
        # 2026-04-30：2025 年报披露截止日是 2026-05-01，尚未可用；
        # 最新可用为 2025 三季报（截止 2025-11-01）
        self.assertEqual(latest_report_date(date(2026, 4, 30)), "20250930")
        self.assertEqual(latest_report_date(date(2026, 9, 1)), "20260630")
        self.assertEqual(latest_report_date(date(2026, 8, 31)), "20260331")
        self.assertEqual(latest_report_date(date(2026, 12, 20)), "20260930")

    def test_ttm_annual_is_cumulative(self):
        cum = {"600000": {"20251231": 2.0}}
        self.assertEqual(ttm_value(cum, "600000", "20251231"), 2.0)

    def test_ttm_quarter_formula(self):
        # 当期累计 + 上年年报 − 上年同期累计
        cum = {"600000": {"20251231": 2.0, "20250331": 0.4, "20260331": 0.6}}
        self.assertAlmostEqual(ttm_value(cum, "600000", "20260331"), 0.6 + 2.0 - 0.4)

    def test_ttm_missing_returns_none(self):
        self.assertIsNone(ttm_value({}, "600000", "20260331"))
        # 缺上年年报
        self.assertIsNone(ttm_value({"600000": {"20260331": 0.6}}, "600000", "20260331"))
        # 缺上年同期
        cum = {"600000": {"20251231": 2.0, "20260331": 0.6}}
        self.assertIsNone(ttm_value(cum, "600000", "20260331"))

    def test_ttm_matches_both_historical_implementations(self):
        """锁定口径：与收敛前 pipeline._ttm / screen.ttm 两份实现等价。"""
        cum = {"600000": {"20241231": 1.5, "20240630": 0.5, "20250630": 0.7,
                          "20251231": 2.0, "20260630": 0.9}}
        for q in ("20250630", "20251231", "20260630"):
            # 历史实现（两份逻辑相同，仅变量名不同）
            e = cum.get("600000", {})
            y, m = int(q[:4]), int(q[4:6])
            cur = e.get(q)
            legacy = None
            if cur is not None:
                if m == 12:
                    legacy = cur
                else:
                    pa, ps = e.get(f"{y-1}1231"), e.get(f"{y-1}{q[4:]}")
                    if pa is not None and ps is not None:
                        legacy = cur + pa - ps
            self.assertEqual(ttm_value(cum, "600000", q), legacy, f"q={q}")


class TestValuation(unittest.TestCase):
    def test_basic_formula(self):
        # 10 元 ×（1000 股 ÷ 2%）= 500,000
        self.assertAlmostEqual(float_market_cap(10.0, 1000.0, 2.0), 500_000.0)

    def test_invalid_inputs_return_nan(self):
        for vol, to in ((None, 2.0), (1000.0, None), (0.0, 2.0), (1000.0, 0.0),
                        (-1.0, 2.0), (1000.0, -2.0), (np.nan, 2.0), (1000.0, np.nan)):
            self.assertTrue(np.isnan(float_market_cap(10.0, vol, to)), f"vol={vol} to={to}")

    def test_matches_three_historical_implementations(self):
        """锁定口径：与收敛前三处内联写法等价。

        panel:  p_raw * (vol / (to / 100.0))            条件 to>0 and vol>0
        screen(_price_volume): raw_close * (v / (t / 100))  条件 t>0 and v>0
        screen(_asof_market): price * (vol / (t_last / 100.0)) 条件 t_last>0 and vol>0
        """
        price, vol, to = 12.34, 987_654.0, 3.21
        legacy_panel = price * (vol / (to / 100.0))
        legacy_pv = price * (vol / (to / 100))
        legacy_asof = price * (vol / (to / 100.0))
        got = float_market_cap(price, vol, to)
        for legacy in (legacy_panel, legacy_pv, legacy_asof):
            self.assertAlmostEqual(got, legacy, places=6)


class TestLimits(unittest.TestCase):
    def test_limit_pct_boards(self):
        self.assertEqual(limit_pct("600000"), 0.10)
        self.assertEqual(limit_pct("000001"), 0.10)
        self.assertEqual(limit_pct("688001"), 0.20)
        self.assertEqual(limit_pct("300750"), 0.20)          # 现行规则（date=None）

    def test_chinext_effective_date(self):
        """创业板 2020-08-24 前 10%、后 20% —— 回测与模拟盘旧实现的分歧点。"""
        self.assertEqual(limit_pct("300750", "2020-01-02"), 0.10)
        self.assertEqual(limit_pct("300750", "2020-08-23"), 0.10)
        self.assertEqual(limit_pct("300750", "2020-08-24"), 0.20)
        self.assertEqual(limit_pct("300750", "2026-12-31"), 0.20)
        # 科创板不受生效日影响
        self.assertEqual(limit_pct("688001", "2020-01-02"), 0.20)

    def test_limit_pct_matches_both_historical_implementations(self):
        """锁定口径：date 给定等价回测旧实现，date=None 等价模拟盘旧实现。"""
        for code in ("600000", "300750", "688001"):
            for d in ("2020-01-02", "2026-12-31"):
                # 回测旧实现
                if code.startswith(("30", "68")):
                    legacy_bt = 0.20 if (code.startswith("68")
                                         or pd.Timestamp(d) >= pd.Timestamp("2020-08-24")) else 0.10
                else:
                    legacy_bt = 0.10
                self.assertEqual(limit_pct(code, d), legacy_bt, f"{code}@{d}")
            # 模拟盘旧实现
            legacy_paper = 0.20 if code.startswith(("30", "68")) else 0.10
            self.assertEqual(limit_pct(code), legacy_paper, code)

    def test_is_limit_up_boundary(self):
        # 主板 10.00 → 涨停价 11.00
        self.assertTrue(is_limit_up(11.00, 10.00, "600000"))
        self.assertFalse(is_limit_up(10.99, 10.00, "600000"))
        # 创业板 20%：10.00 → 12.00
        self.assertTrue(is_limit_up(12.00, 10.00, "300750"))
        self.assertFalse(is_limit_up(11.00, 10.00, "300750"))

    def test_is_limit_up_guards(self):
        self.assertFalse(is_limit_up(11.0, 0.0, "600000"))
        self.assertFalse(is_limit_up(11.0, -1.0, "600000"))
        self.assertFalse(is_limit_up(11.0, None, "600000"))
        self.assertFalse(is_limit_up(None, 10.0, "600000"))
        self.assertFalse(is_limit_up(np.nan, 10.0, "600000"))
        self.assertFalse(is_limit_up(11.0, np.nan, "600000"))

    def test_limit_up_closed_guards(self):
        s = pd.Series([10.0, 11.0], index=pd.to_datetime(["2026-12-30", "2026-12-31"]))
        # 正常：12-31 收 11.00 vs 前收 10.00 → 主板涨停
        self.assertTrue(limit_up_closed("600000", pd.Timestamp("2026-12-31"), {"600000": s}))
        # 代码不在字典
        self.assertFalse(limit_up_closed("999999", pd.Timestamp("2026-12-31"), {"600000": s}))
        # 无前一根（i<1）
        self.assertFalse(limit_up_closed("600000", pd.Timestamp("2026-12-30"), {"600000": s}))
        # 超出 10 日守卫
        self.assertFalse(limit_up_closed("600000", pd.Timestamp("2027-02-01"), {"600000": s}))


class TestFilters(unittest.TestCase):
    def _df(self):
        return pd.DataFrame({
            "name": ["甲", "ST乙", "丙", "丁", "戊"],
            "price": [10.0, 5.0, 2.5, 8.0, np.nan],
            "amount": [6e7, 6e7, 2e7, 6e7, 6e7],
            "market_cap": [5e9, 5e9, 5e9, 1e9, 5e9],
            "pe_ttm": [20.0, 20.0, 20.0, 20.0, 20.0],
            "pb": [2.0, 2.0, 2.0, 2.0, 2.0],
            "eps_ttm": [0.5, 0.5, 0.5, 0.5, 0.5],
        })

    def test_apply_filters_does_not_mutate_input(self):
        df = self._df()
        before = df.copy()
        apply_filters(df, {"exclude_st": True}, [])
        pd.testing.assert_frame_equal(df, before)

    def test_normalize_does_not_mutate_input(self):
        df = pd.DataFrame({"size": [1e9, 2e9], "turnover": [2.0, 4.0]})
        before = df.copy()
        normalize_panel_columns(df)
        pd.testing.assert_frame_equal(df, before)

    def test_normalize_fills_amount_and_market_cap(self):
        df = pd.DataFrame({"size": [1e9, 2e9], "turnover": [2.0, 4.0]})
        out = normalize_panel_columns(df)
        self.assertAlmostEqual(float(out["amount"].iloc[0]), 1e9 * 2.0 / 100.0)
        self.assertAlmostEqual(float(out["market_cap"].iloc[0]), 1e9)

    def test_normalize_keeps_existing_columns(self):
        df = pd.DataFrame({"size": [1e9], "turnover": [2.0],
                           "amount": [123.0], "market_cap": [456.0]})
        out = normalize_panel_columns(df)
        self.assertEqual(float(out["amount"].iloc[0]), 123.0)
        self.assertEqual(float(out["market_cap"].iloc[0]), 456.0)

    def test_normalize_matches_three_historical_copies(self):
        """锁定口径：与收敛前 filters/monitor/reweight 三处复制品等价。"""
        df = pd.DataFrame({"size": [1e9, 2e9], "turnover": [2.0, 4.0]})
        d = df.copy()
        if "amount" not in d:
            d["amount"] = d["size"] * d["turnover"] / 100.0
        if "market_cap" not in d:
            d["market_cap"] = d["size"]
        pd.testing.assert_frame_equal(normalize_panel_columns(df), d)

    def test_apply_panel_filters_uses_normalize(self):
        class _Rule:
            filters = {"exclude_st": True, "min_amount": 1e6}
            factors = []

        cs = pd.DataFrame({"name": ["甲", "ST乙"], "price": [10.0, 10.0],
                           "size": [1e9, 1e9], "turnover": [2.0, 2.0],
                           "pe_ttm": [10.0, 10.0], "pb": [1.0, 1.0], "eps_ttm": [1.0, 1.0]})
        out = apply_panel_filters(cs, _Rule())
        self.assertEqual(out["name"].tolist(), ["甲"])


if __name__ == "__main__":
    unittest.main()
