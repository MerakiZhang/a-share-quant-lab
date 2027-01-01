"""交易日历缓存覆盖判定测试（openspec change: fix-trade-calendar-coverage）。

覆盖 data-warehouse 规格「交易日历前瞻缓存」：
- 缓存命中条件为「新鲜 且 覆盖至今日」，覆盖不足时忽略新鲜度强制重拉
- 失败降级语义不变：回退旧缓存并告警；无缓存返回空而不抛异常

用 paths.override 隔离 IO，mock 掉唯一网络入口 sources.fetch_trade_calendar_raw。
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import paths  # noqa: E402
from core.data import calendar as C  # noqa: E402

TODAY = date.today()


def _cal(dates):
    return pd.DataFrame({"date": pd.to_datetime(list(dates))})


class TestCoversToday(unittest.TestCase):
    def test_empty_is_not_covered(self):
        self.assertFalse(C.covers_today(None, TODAY))
        self.assertFalse(C.covers_today(_cal([]), TODAY))

    def test_max_before_today_not_covered(self):
        self.assertFalse(C.covers_today(_cal([TODAY - timedelta(days=1)]), TODAY))

    def test_max_equals_today_covered(self):
        self.assertTrue(C.covers_today(_cal([TODAY]), TODAY))

    def test_max_after_today_covered(self):
        self.assertTrue(C.covers_today(_cal([TODAY + timedelta(days=30)]), TODAY))

    def test_month_end_non_trading_day_still_covered(self):
        """回归防护：不得退回「覆盖至自然月末」判据。

        自然月末若非交易日，完整日历的最大日期会小于月末——用月末判据会永远
        误判为覆盖不足而每次重拉。max>=今日 判据不应有此缺陷。
        """
        # 构造：缓存完整覆盖到当月最后一个交易日（早于自然月末）
        month_end = pd.Timestamp(TODAY) + pd.offsets.MonthEnd(0)
        last_trading = month_end - pd.Timedelta(days=1)
        df = _cal([last_trading])
        self.assertLess(pd.Timestamp(df["date"].max()), month_end)   # 确实小于自然月末
        self.assertTrue(C.covers_today(df, TODAY))                  # 但仍应判为覆盖


class TestUpdateTradeCalendar(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        (self.tmp / "calendar").mkdir(parents=True)
        self.path = self.tmp / "calendar" / "trade_dates.parquet"
        self._cm = paths.override(data=self.tmp)
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._tmp.cleanup()

    def _write(self, dates, age_days=0):
        _cal(dates).to_parquet(self.path, index=False)
        if age_days:
            old = (pd.Timestamp.now() - pd.Timedelta(days=age_days)).timestamp()
            os.utime(self.path, (old, old))

    def _refetch_ok(self, dates):
        return mock.patch.object(C.sources, "fetch_trade_calendar_raw",
                                 return_value=pd.DataFrame({0: pd.to_datetime(list(dates))}))

    def test_fresh_and_covering_uses_cache_without_network(self):
        self._write([TODAY - timedelta(days=5), TODAY + timedelta(days=30)])
        with mock.patch.object(C.sources, "fetch_trade_calendar_raw",
                               side_effect=AssertionError("不应触网")) as m:
            out = C.update_trade_calendar()
        self.assertEqual(m.call_count, 0)
        self.assertEqual(len(out), 2)

    def test_fresh_but_not_covering_forces_refetch(self):
        """核心场景：缓存 7 天内但未覆盖今日 → 忽略新鲜度重拉。"""
        self._write([TODAY - timedelta(days=30), TODAY - timedelta(days=1)])
        with self._refetch_ok([TODAY, TODAY + timedelta(days=30)]) as m:
            out = C.update_trade_calendar()
        self.assertEqual(m.call_count, 1, "覆盖不足应强制重拉")
        self.assertEqual(pd.to_datetime(out["date"]).max().date(), TODAY + timedelta(days=30))

    def test_not_covering_and_refetch_fails_falls_back(self):
        self._write([TODAY - timedelta(days=1)])
        with mock.patch.object(C.sources, "fetch_trade_calendar_raw",
                               side_effect=ConnectionError("down")):
            out = C.update_trade_calendar()          # 不得抛异常
        self.assertIsNotNone(out)
        self.assertEqual(pd.to_datetime(out["date"]).max().date(), TODAY - timedelta(days=1))

    def test_no_cache_and_refetch_fails_returns_none(self):
        self.assertFalse(self.path.exists())
        with mock.patch.object(C.sources, "fetch_trade_calendar_raw",
                               side_effect=ConnectionError("down")):
            out = C.update_trade_calendar()          # 不得抛异常
        self.assertIsNone(out)

    def test_stale_cache_refetches_even_if_covering(self):
        """原有行为保持：超过 7 天即使覆盖充足也重拉。"""
        self._write([TODAY + timedelta(days=30)], age_days=10)
        with self._refetch_ok([TODAY + timedelta(days=60)]) as m:
            C.update_trade_calendar()
        self.assertEqual(m.call_count, 1)

    def test_force_refetches_even_if_fresh_and_covering(self):
        self._write([TODAY + timedelta(days=30)])
        with self._refetch_ok([TODAY + timedelta(days=60)]) as m:
            C.update_trade_calendar(force=True)
        self.assertEqual(m.call_count, 1)

    def test_refetch_persists_and_sorts(self):
        self.assertFalse(self.path.exists())
        with self._refetch_ok([TODAY + timedelta(days=2), TODAY - timedelta(days=2)]):
            out = C.update_trade_calendar()
        self.assertTrue(self.path.exists())
        self.assertTrue(pd.to_datetime(out["date"]).is_monotonic_increasing)


if __name__ == "__main__":
    unittest.main()
