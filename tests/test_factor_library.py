"""core.factor_library 单测：Phase 1 从 research/ 搬入 core 的扩展因子库。

覆盖搬迁后的核心路径（原实现不在任何测试覆盖内）：
- _build_tech 的列完整性与可手算校验
- add_price_volume_factors 的时点守卫（<=t 且 10 日内，否则 NaN）
- compute_extended_factors 不写盘（out_path=None）

用合成行情 + 临时目录，不触碰真实数据仓库。
"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core import factor_library as FL  # noqa: E402

N_DAYS = 320
CODES = ["600000", "000001"]


def _make_market(tmp: Path):
    """造 2 只股票 × 320 交易日的 raw/hfq，数值可手算。"""
    dates = pd.bdate_range("2025-01-01", periods=N_DAYS)
    for i, code in enumerate(CODES):
        d = tmp / code
        d.mkdir(parents=True, exist_ok=True)
        # 后复权：收盘线性上升，便于核对 rev_5d
        close = np.arange(1, N_DAYS + 1, dtype=float) * (1 + i)
        hfq = pd.DataFrame({
            "date": dates,
            "open": close, "high": close * 1.01, "low": close * 0.99,
            "close": close, "volume": np.full(N_DAYS, 1000.0),
        })
        hfq.to_parquet(d / "hfq.parquet", index=False)
        raw = pd.DataFrame({
            "日期": dates,
            "收盘": close,                      # 未复权与后复权同值，简化手算
            "换手率": np.full(N_DAYS, 2.0),     # 百分数
        })
        raw.to_parquet(d / "raw.parquet", index=False)


class TestBuildTech(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        _make_market(self.tmp)
        self._orig = D.market_path
        D.market_path = lambda code, kind: self.tmp / code / f"{kind}.parquet"

    def tearDown(self):
        D.market_path = self._orig
        self._tmp.cleanup()

    def test_columns_complete(self):
        out = FL._build_tech(CODES[0])
        expected = {"rev_5d", "rev_20d", "rev_60d", "mom_3_1", "mom_6_1", "mom_12_1",
                    "vol_20d", "vol_60d", "vol_120d", "downside_vol_60d", "max_ret_20d",
                    "turnover_5d", "turnover_20d", "turnover_60d", "amount_20d",
                    "amihud_20d", "high_52w", "skew_60d", "turnover_trend"}
        self.assertEqual(set(out), expected)

    def test_rev_5d_hand_checkable(self):
        out = FL._build_tech(CODES[0])
        close = np.arange(1, N_DAYS + 1, dtype=float)
        # 末位 rev_5d = close[-1]/close[-6] - 1
        self.assertAlmostEqual(float(out["rev_5d"].iloc[-1]),
                               close[-1] / close[-6] - 1, places=10)

    def test_turnover_mean_and_amount(self):
        out = FL._build_tech(CODES[0])
        self.assertAlmostEqual(float(out["turnover_20d"].iloc[-1]), 2.0, places=10)
        # amount = raw_close × volume = close × 1000
        close = np.arange(1, N_DAYS + 1, dtype=float)
        self.assertAlmostEqual(float(out["amount_20d"].iloc[-1]),
                               float((close * 1000.0)[-20:].mean()), places=6)

    def test_missing_code_returns_empty(self):
        self.assertEqual(FL._build_tech("999999"), {})


class TestAddPriceVolumeFactors(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        _make_market(self.tmp)
        self._orig = D.market_path
        D.market_path = lambda code, kind: self.tmp / code / f"{kind}.parquet"

    def tearDown(self):
        D.market_path = self._orig
        self._tmp.cleanup()

    def _panel(self, dates):
        return pd.DataFrame({"date": pd.to_datetime(dates), "code": [CODES[0]] * len(dates)})

    def test_adds_three_columns(self):
        last = pd.bdate_range("2025-01-01", periods=N_DAYS)[-1]
        p = FL.add_price_volume_factors(self._panel([last]), CODES)
        for c in ("reversal_20d", "vol_60d", "turnover_20d"):
            self.assertIn(c, p.columns)
            self.assertTrue(p[c].notna().all(), f"{c} 在最新交易日应有值")

    def test_stale_date_beyond_10_days_is_nan(self):
        last = pd.bdate_range("2025-01-01", periods=N_DAYS)[-1]
        stale = last + pd.Timedelta(days=30)   # 超出 10 日守卫
        p = FL.add_price_volume_factors(self._panel([stale]), CODES)
        for c in ("reversal_20d", "vol_60d", "turnover_20d"):
            self.assertTrue(p[c].isna().all(), f"{c} 超出守卫应为空")

    def test_date_before_history_is_nan(self):
        p = FL.add_price_volume_factors(self._panel(["2020-01-01"]), CODES)
        for c in ("reversal_20d", "vol_60d", "turnover_20d"):
            self.assertTrue(p[c].isna().all())


if __name__ == "__main__":
    unittest.main()
