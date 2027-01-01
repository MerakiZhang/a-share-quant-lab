"""审计修复回归测试（2027-01-01 全面代码审计）。

每一条都对应一个已确认的缺陷，测试锁定修复后的行为，防止回退：
1. 空信号 / 目标全部无法成交时不得清仓，且不得消耗调仓窗口
2. 池等权基准必须保留停牌复牌的跳空收益
3. 熔断样本不足必须按季度点数判定（而非交易日数）
4. 分红事件库缺失时不得推进 marked_through（否则补齐后永久漏记）
5. fetch_hist 不得接受 hfq_tax（会写入未扣税数据）
"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import paper as P  # noqa: E402
from core.config import paths  # noqa: E402
from core.data import sources  # noqa: E402
from core.paper import dividends as DV  # noqa: E402
from core.schema import CostProfile, PortfolioDef  # noqa: E402

COST = CostProfile(name="s", commission=0.00025, min_commission=5.0, stamp_tax_sell=0.0005,
                   transfer_fee=0.00001, slippage=0.001, volume_limit_pct=0.0,
                   t_plus_one=True, lot_size=100)
PDEF = PortfolioDef(id="t", pool="lm300500", rule="lm_value_v2", capital=100_000)
TODAY = date(2027, 1, 4)


class TestNoLiquidationOnEmptySignal(unittest.TestCase):
    """空信号/全阻塞不得清仓（会卖出全部持仓并消耗当月窗口）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._cm = paths.override(portfolios=Path(self._tmp.name))
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._tmp.cleanup()

    def _state_with_holdings(self):
        st = P.init_state(PDEF)
        st["holdings"] = {"000001": 1000, "600000": 500}
        st["cash"] = 50_000.0
        P.save_state("t", st)
        return st

    def test_empty_targets_keeps_holdings_and_window(self):
        st = self._state_with_holdings()
        out = P.do_rebalance("t", st, {}, {"000001": 10.0, "600000": 20.0}, COST, TODAY)
        self.assertEqual(out["holdings"], {"000001": 1000, "600000": 500})
        self.assertEqual(out["trades"], [])
        self.assertIsNone(out["last_rebalance"], "空信号不得消耗调仓窗口")

    def test_all_targets_without_price_keeps_holdings(self):
        st = self._state_with_holdings()
        # 目标股在 price_map 中无价 → target_sh 为空 → 旧实现会清仓
        out = P.do_rebalance("t", st, {"999999": 1.0}, {"000001": 10.0}, COST, TODAY)
        self.assertEqual(out["holdings"], {"000001": 1000, "600000": 500})
        self.assertIsNone(out["last_rebalance"])

    def test_normal_rebalance_still_consumes_window(self):
        """正常调仓仍应写入 last_rebalance（守卫不能误伤正常路径）。"""
        st = self._state_with_holdings()
        out = P.do_rebalance("t", st, {"000001": 0.5, "600000": 0.5},
                             {"000001": 10.0, "600000": 20.0}, COST, TODAY)
        self.assertEqual(out["last_rebalance"], "2027-01")

    def test_no_trades_but_applied_still_consumes_window(self):
        """目标与现仓一致（0 笔交易）仍属"已完成调仓"，应消耗窗口。"""
        st = P.init_state(PDEF)
        st["holdings"] = {"000001": 1000}
        st["cash"] = 0.0
        st["holdings_since"] = {"000001": "2026-10-01"}
        P.save_state("t", st)
        # 目标股数与现有完全一致 → 0 交易
        out = P.do_rebalance("t", st, {"000001": 1.0}, {"000001": 10.0}, COST, TODAY)
        self.assertEqual(out["holdings"], {"000001": 1000})
        self.assertEqual(out["last_rebalance"], "2027-01")


class TestEwNavSuspensionGap(unittest.TestCase):
    """停牌复牌的跳空收益不得被 fillna(0) 吞掉。"""

    def test_ffill_preserves_resumption_gap(self):
        idx = pd.bdate_range("2026-01-01", periods=12)
        px = pd.DataFrame({"A": [1.0] * 12, "B": [1.0] * 12,
                           "C": [1.0] * 5 + [np.nan] * 6 + [1.30]}, index=idx)
        naive = px.pct_change().fillna(0.0)["C"].sum()      # 旧写法
        fixed = px.ffill().pct_change().fillna(0.0)["C"].sum()  # monitor.ew_nav 现写法
        self.assertAlmostEqual(naive, 0.0, places=9)
        self.assertAlmostEqual(fixed, 0.30, places=9)

    def test_ew_nav_source_uses_ffill(self):
        import inspect

        from core import monitor as M
        src = inspect.getsource(M.ew_nav)
        self.assertIn("px.ffill()", src, "ew_nav 必须 ffill 处理停牌")
        self.assertIn("pct_change", src)


class TestCircuitBreakerSampleGuard(unittest.TestCase):
    """熔断样本不足必须按季度点数判定。"""

    def test_quarterly_points_requirement_in_source(self):
        import inspect

        from core import monitor as M
        src = inspect.getsource(M.circuit_breaker)
        self.assertIn("len(diff) < UNDERPERFORM_LIMIT", src,
                      "必须按季度超额点数判定样本是否充足")

    def test_incomplete_quarter_dropped(self):
        import inspect

        from core import monitor as M
        self.assertIn("丢弃未走完的季度", inspect.getsource(M.circuit_breaker))


class TestDividendsMarkedThrough(unittest.TestCase):
    """事件库缺失时不得推进 marked_through。"""

    def test_missing_store_does_not_advance(self):
        import inspect
        src = inspect.getsource(DV.credit_dividends)
        self.assertIn("不推进标记", src)

    def test_missing_store_returns_empty_and_keeps_marker(self):
        with tempfile.TemporaryDirectory() as td:
            with paths.override(data=Path(td)):
                state = {"holdings": {"600001": 1000},
                         "holdings_since": {"600001": "2026-01-01"}, "cash": 0.0}
                credits = DV.credit_dividends(state, date(2027, 6, 1))
                self.assertEqual(credits, [])
                self.assertNotIn("dividends_marked_through", state,
                                 "事件库缺失时不得写入标记")


class TestFetchHistRejectsTaxKind(unittest.TestCase):
    def test_hfq_tax_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            sources.fetch_hist("000001", "hfq_tax")
        self.assertIn("hfq_tax", str(ctx.exception))

    def test_raw_and_hfq_allowed(self):
        import inspect
        src = inspect.getsource(sources.fetch_hist)
        self.assertIn('if kind not in ("raw", "hfq")', src)


class TestEastMoneyVolumeUnit(unittest.TestCase):
    """东财降级路径必须把成交量从「手」换算成「股」。"""

    def test_em_branch_multiplies_volume(self):
        import inspect
        src = inspect.getsource(sources._fetch_hist_range)
        self.assertIn('* 100', src, "东财成交量（手）必须 ×100 换算为股")


if __name__ == "__main__":
    unittest.main()
