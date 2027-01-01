"""核心逻辑单元测试（新架构版）：PIT / 中性化 / 模拟盘成本 / 涨停 / 税因子。"""
import sys
import tempfile
import unittest
import unittest.mock
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.pipeline import avail_date, latest_report_date  # noqa: E402
from core.factors import neutral_rank  # noqa: E402
from core import paper as P  # noqa: E402
from core.config import paths  # noqa: E402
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
        self._cm = paths.override(portfolios=Path(self._tmp.name))
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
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

    def test_monthly_override_window(self):
        pdef = PortfolioDef(id="t4", pool="lm300500", rule="lm_value_v2", rebalance="monthly")
        state = P.init_state(pdef)
        months = set(range(1, 13))
        # 12月首个交易日=12-01（周二，交易日）→ 窗口内
        ok, _ = P.rebalance_status(state, today=date(2026, 12, 1), months=months)
        self.assertTrue(ok)
        # 错过不补
        ok2, msg = P.rebalance_status(state, today=date(2026, 12, 26), months=months)
        self.assertFalse(ok2)
        self.assertIn("错过", msg)
        # 本月已调仓
        state["last_rebalance"] = "2026-12"
        ok3, _ = P.rebalance_status(state, today=date(2026, 12, 1), months=months)
        self.assertFalse(ok3)


class TestLimitUpAndValuation(unittest.TestCase):
    """涨停判定基准日 + 停牌估值兜底（2026-12-21 全面体检修复项）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.raw_dir = Path(self._tmp.name)
        # 999999：1/2 收盘 10.0，1/5 收盘 11.0（涨停）
        pd.DataFrame({"日期": pd.to_datetime(["2026-01-02", "2026-01-05"]),
                      "收盘": [10.0, 11.0], "换手率": [1.0, 1.0]}).to_parquet(
            self.raw_dir / "999999_raw.parquet", index=False)
        self._patch = unittest.mock.patch(
            "core.data.market_path",
            lambda code, kind: self.raw_dir / f"{code}_{kind}.parquet")
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_limit_up_uses_prior_close_even_if_raw_has_today(self):
        # raw 已含执行日(1/5)数据：基准必须取 1/2 的 10.0，11.0 应判涨停
        blocked = P.limit_up_codes({"999999"}, {"999999": 11.0}, today=date(2026, 1, 5))
        self.assertIn("999999", blocked)
        # 未涨停（10.5 < 11.0）不应误杀
        blocked2 = P.limit_up_codes({"999999"}, {"999999": 10.5}, today=date(2026, 1, 5))
        self.assertNotIn("999999", blocked2)

    def test_mark_to_market_missing_price_falls_back_to_raw(self):
        pdef = PortfolioDef(id="t3", pool="lm300500", rule="lm_value_v2", capital=100_000)
        # 必须先重定向再 init_state，否则污染真实 portfolios/ 目录
        with paths.override(portfolios=self.raw_dir):
            state = P.init_state(pdef)
            state["holdings"] = {"999999": 1000}
            state["cash"] = 90_000
            nav = P.mark_to_market("t3", state, {}, today=date(2026, 1, 6))
        # 快照缺价 → 沿用 raw 最近收盘 11.0，而非计 0
        self.assertAlmostEqual(nav, 90_000 + 1000 * 11.0, places=2)


class TestDeltaRebalance(unittest.TestCase):
    """差额调仓：同目标重复调仓不应重复计费；权重漂移只交易差额。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._cm = paths.override(portfolios=Path(self._tmp.name))
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._tmp.cleanup()

    def test_same_target_no_churn(self):
        pdef = PortfolioDef(id="d1", pool="lm300500", rule="lm_value_v3", capital=1_000_000)
        state = P.init_state(pdef)
        cost = CostProfile()
        px = {"600001": 10.0}
        P.do_rebalance("d1", state, {"600001": 1.0}, px, cost, today=date(2027, 1, 4))
        cash1, sh1 = state["cash"], state["holdings"]["600001"]
        P.do_rebalance("d1", state, {"600001": 1.0}, px, cost, today=date(2027, 2, 1))
        self.assertEqual(state["holdings"]["600001"], sh1)
        self.assertAlmostEqual(state["cash"], cash1, places=2)
        self.assertEqual(len([t for t in state["trades"] if t["code"] == "600001"]), 1)

    def test_weight_drift_trades_only_delta(self):
        pdef = PortfolioDef(id="d2", pool="lm300500", rule="lm_value_v3", capital=1_000_000)
        state = P.init_state(pdef)
        cost = CostProfile()
        P.do_rebalance("d2", state, {"600001": 0.5, "600002": 0.5},
                       {"600001": 10.0, "600002": 10.0}, cost, today=date(2027, 1, 4))
        sh1, sh2 = state["holdings"]["600001"], state["holdings"]["600002"]
        n_before = len(state["trades"])
        # 600001 涨到 20：只卖 600001 超配部分、买 600002 低配部分，不清仓
        P.do_rebalance("d2", state, {"600001": 0.5, "600002": 0.5},
                       {"600001": 20.0, "600002": 10.0}, cost, today=date(2027, 2, 1))
        new_trades = state["trades"][n_before:]
        sells = [t for t in new_trades if t["side"] == "sell"]
        buys = [t for t in new_trades if t["side"] == "buy"]
        self.assertTrue(sells and all(t["code"] == "600001" for t in sells))
        self.assertTrue(buys and all(t["code"] == "600002" for t in buys))
        self.assertGreater(state["holdings"]["600001"], 0)
        self.assertLess(sells[0]["shares"], sh1)  # 只卖差额
        v1 = state["holdings"]["600001"] * 20.0
        v2 = state["holdings"]["600002"] * 10.0
        self.assertLess(abs(v1 - v2) / (v1 + v2), 0.02)


class TestDividendCredit(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        pd.DataFrame({
            "代码": ["600001", "600001"],
            "ex_date": pd.to_datetime(["2027-05-20", "2027-02-10"]),
            "dps": [1.0, 0.5],
        }).to_parquet(self.dir / "dividends.parquet", index=False)
        self._p1 = unittest.mock.patch("core.data.fundamental_path",
                                       lambda name: self.dir / f"{name}.parquet")
        self._cm = paths.override(portfolios=self.dir)
        self._p1.start()
        self._cm.__enter__()

    def tearDown(self):
        self._p1.stop()
        self._cm.__exit__(None, None, None)
        self._tmp.cleanup()

    def test_credit_entitled_only_and_tax_10pct(self):
        state = {"holdings": {"600001": 1000}, "holdings_since": {"600001": "2027-01-04"}, "cash": 0.0}
        credits = P.credit_dividends(state, date(2027, 6, 1))
        # 两次除息均在持有之后 → 1000*(1.0+0.5)*0.9 = 1350
        self.assertEqual(len(credits), 2)
        self.assertAlmostEqual(state["cash"], 1350.0, places=2)
        # 幂等：同日重跑不重复入账
        self.assertEqual(P.credit_dividends(state, date(2027, 6, 1)), [])
        self.assertAlmostEqual(state["cash"], 1350.0, places=2)
        # 买入晚于首次除息 → 只入账第二次
        state2 = {"holdings": {"600001": 1000}, "holdings_since": {"600001": "2027-03-01"}, "cash": 0.0}
        c2 = P.credit_dividends(state2, date(2027, 6, 1))
        self.assertEqual(len(c2), 1)
        self.assertAlmostEqual(state2["cash"], 900.0, places=2)


class TestRebalanceWindow(unittest.TestCase):
    def test_first_trading_day_and_calendar_lag_warning(self):
        cal = pd.DatetimeIndex(pd.to_datetime(["2026-12-31", "2027-01-04", "2027-01-05"]))
        state = {"last_rebalance": None}
        ok, _ = P.rebalance_status(state, date(2027, 1, 4), months=set(range(1, 13)), cal=cal)
        self.assertTrue(ok)
        ok_later, msg_later = P.rebalance_status(state, date(2027, 1, 5), months=set(range(1, 13)), cal=cal)
        self.assertFalse(ok_later)
        self.assertIn("错过", msg_later)
        # 日历未覆盖本月 → 明确"无法判定"，不再静默返回"等待首个交易日"
        cal_lag = pd.DatetimeIndex(pd.to_datetime(["2026-11-30", "2026-12-31"]))
        ok2, msg2 = P.rebalance_status(state, date(2027, 1, 4), months=set(range(1, 13)), cal=cal_lag)
        self.assertFalse(ok2)
        self.assertIn("无法判定", msg2)


class TestTaxFormula(unittest.TestCase):
    def test_factor_below_one(self):
        close_ex, dps = 10.0, 0.5
        f = (close_ex + 0.9 * dps) / (close_ex + dps)
        self.assertLess(f, 1.0)
        self.assertGreater(f, 0.9)


class TestSharedFilters(unittest.TestCase):
    def test_apply_filters_all_conditions(self):
        from core.domain.filters import apply_filters
        df = pd.DataFrame({
            "name": ["A", "ST甲", "B", "C", "D", "E"],
            "price": [10.0, 5.0, 2.5, 10.0, 10.0, 10.0],
            "amount": [1e8, 1e8, 1e8, 2e7, 1e8, 1e8],
            "market_cap": [5e9] * 6,
            "pe_ttm": [10.0, 10.0, 10.0, 10.0, 70.0, 10.0],
            "pb": [1.0, 1.0, 1.0, 1.0, 1.0, 12.0],
            "eps_ttm": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        })
        f = {"exclude_st": True, "min_amount": 5e7, "min_market_cap": 3e9,
             "pe_range": [0, 60], "pb_max": 10, "min_price": 3.0, "min_eps_ttm": 0.05}
        out = apply_filters(df, f, ["pb", "pe_ttm"])
        self.assertEqual(list(out["name"]), ["A"])


class TestTradingDay(unittest.TestCase):
    def test_prev_trading_day(self):
        cal = pd.DatetimeIndex(pd.to_datetime(["2026-12-31", "2027-01-04", "2027-01-05"]))
        self.assertEqual(P.prev_trading_day(date(2027, 1, 4), cal=cal), date(2026, 12, 31))


class TestLimitUpKeepHolding(unittest.TestCase):
    """已持有且仍在目标中的涨停股：应维持现仓，不得被当涨停剔除而清仓。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        pd.DataFrame({"日期": pd.to_datetime(["2026-01-02", "2026-01-05"]),
                      "收盘": [10.0, 11.0], "换手率": [1.0, 1.0]}).to_parquet(
            self.dir / "999999_raw.parquet", index=False)
        self._patch_mkt = unittest.mock.patch(
            "core.data.market_path", lambda code, kind: self.dir / f"{code}_{kind}.parquet")
        self._patch_mkt.start()
        self._patch_div = unittest.mock.patch(
            "core.data.fundamental_path", lambda name: self.dir / f"{name}.parquet")
        self._patch_div.start()
        self._cm = paths.override(portfolios=self.dir)
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._patch_div.stop()
        self._patch_mkt.stop()
        self._tmp.cleanup()

    def test_held_limit_up_target_kept(self):
        state = {"holdings": {"999999": 1000}, "holdings_since": {"999999": "2026-01-02"},
                 "cash": 1000.0, "trades": [], "nav": [], "last_rebalance": "2026-01"}
        P.do_rebalance("t", state, {"999999": 1.0}, {"999999": 11.0}, CostProfile(), today=date(2026, 1, 5))
        self.assertEqual(state["holdings"].get("999999"), 1000)
        self.assertEqual(len(state["trades"]), 0)


class TestDividendBackfill(unittest.TestCase):
    """旧状态缺 holdings_since 也应能入账分红（按 last_rebalance 推断）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        pd.DataFrame({"代码": ["600001"], "ex_date": pd.to_datetime(["2027-02-10"]), "dps": [1.0]}
                     ).to_parquet(self.dir / "dividends.parquet", index=False)
        self._p = unittest.mock.patch("core.data.fundamental_path",
                                      lambda name: self.dir / f"{name}.parquet")
        self._p.start()
        self._cm = paths.override(portfolios=self.dir)
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._p.stop()
        self._tmp.cleanup()

    def test_backfill_since(self):
        state = {"holdings": {"600001": 1000}, "cash": 0.0, "last_rebalance": "2027-01",
                 "created": "2027-01-02T10:00:00"}
        credits = P.credit_dividends(state, date(2027, 3, 1))
        self.assertEqual(len(credits), 1)
        self.assertAlmostEqual(state["cash"], 900.0, places=2)


class TestSmallCashMinCommission(unittest.TestCase):
    """资金极小：最低佣金不得导致现金为负。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._cm = paths.override(portfolios=self.dir)
        self._cm.__enter__()
        self._p = unittest.mock.patch("core.data.fundamental_path",
                                      lambda name: self.dir / f"{name}.parquet")
        self._p.start()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._p.stop()
        self._tmp.cleanup()

    def test_no_negative_cash(self):
        state = {"holdings": {}, "cash": 1005.0, "trades": [], "nav": [], "last_rebalance": None}
        P.do_rebalance("t", state, {"600001": 1.0}, {"600001": 10.0}, CostProfile(), today=date(2027, 1, 4))
        self.assertGreaterEqual(state["cash"], 0.0)


class TestAsofMarketCap(unittest.TestCase):
    """asof 重建的 market_cap 必须用流通市值代理（price*vol/turnover），与研究面板 size 同口径。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        n = 70
        dates = pd.bdate_range("2026-08-01", periods=n)
        raw = pd.DataFrame({"日期": dates, "收盘": 10.0, "换手率": 2.0})
        hfq = pd.DataFrame({"date": dates, "open": 10.0, "high": 10.0, "low": 10.0,
                            "close": 10.0, "volume": 1_000_000.0})
        raw.to_parquet(self.dir / "999999_raw.parquet", index=False)
        hfq.to_parquet(self.dir / "999999_hfq.parquet", index=False)
        self._patch = unittest.mock.patch(
            "core.data.market_path", lambda code, kind: self.dir / f"{code}_{kind}.parquet")
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_float_mcap_proxy_matches_panel_formula(self):
        from core.screening.asof import asof_market
        ref = "2026-11-06"
        df = asof_market(["999999"], ref, {"999999": 1e9},
                          {"size", "amount_20d", "amihud_20d"})
        row = df.loc["999999"]
        # 流通市值代理 = 10 * (1e6 / (2/100)) = 5e8；若误用总市值会是 10*1e9=1e10
        self.assertAlmostEqual(float(row["market_cap"]), 5e8, places=0)
        self.assertAlmostEqual(float(row["size"]), 5e8, places=0)


class TestMonitorMissingColumn(unittest.TestCase):
    """面板缺因子列时监测应降级标记 no_data，而不是崩溃。"""

    def test_missing_factor_column_degrades(self):
        import core.monitor as M
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "panel.parquet"
            pd.DataFrame({"date": pd.to_datetime(["2026-11-30"] * 3),
                          "code": ["000001", "000002", "000003"],
                          "industry": ["银行", "制造", "制造"],
                          "fwd_ret_3m": [0.01, 0.02, -0.01]}).to_parquet(p, index=False)
            orig = M.D.panel_path
            M.D.panel_path = lambda pool: p
            try:
                out = M.rolling_ic("x", {"amihud_20d": False}, rule=None)
            finally:
                M.D.panel_path = orig
        self.assertIn("no_data", out["amihud_20d"]["status"])


if __name__ == "__main__":
    unittest.main()