"""数据增量更新逻辑测试：新鲜度判定 / 续尾 / 复权漂移全量重拉 / 停牌无新数据。"""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import akshare as ak  # noqa: E402

from core import data as D  # noqa: E402
from core.config import paths  # noqa: E402


def _hfq(dates, closes):
    return pd.DataFrame({"date": pd.to_datetime(dates), "open": closes,
                         "high": closes, "low": closes, "close": closes,
                         "volume": [1000] * len(dates)})


class TestUpdateHist(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._patch = unittest.mock.patch(
            "core.data.store.market_path", lambda code, kind: self.dir / f"{code}_{kind}.parquet")
        self._patch.start()
        # 本地已有 12-15 ~ 12-18，收盘 10/11/12/13
        _hfq(["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"],
             [10.0, 11.0, 12.0, 13.0]).to_parquet(self.dir / "t_hfq.parquet", index=False)

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_fresh_when_local_at_target(self):
        st = D.update_hist("t", "hfq", "2026-12-18")
        self.assertEqual(st, "fresh")

    def test_append_tail_with_consistent_overlap(self):
        tail = _hfq(["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22"],
                    [12.0, 13.0, 14.0, 15.0])
        with unittest.mock.patch("core.data.sources._fetch_hist_range", return_value=tail) as m:
            st = D.update_hist("t", "hfq", "2026-12-22")
        self.assertEqual(st, "updated")
        self.assertEqual(m.call_count, 1)  # 未触发全量重拉
        df = pd.read_parquet(self.dir / "t_hfq.parquet")
        self.assertEqual(len(df), 6)
        self.assertEqual(df["date"].max(), pd.Timestamp("2026-12-22"))
        self.assertTrue(df["date"].is_monotonic_increasing)

    def test_refetch_on_overlap_drift(self):
        # 重叠日收盘不一致（复权基准漂移）→ 全量重拉
        tail = _hfq(["2026-12-18", "2026-12-21"], [99.0, 100.0])
        full = _hfq(["2026-12-15", "2026-12-18", "2026-12-21"], [97.0, 99.0, 100.0])
        with unittest.mock.patch("core.data.sources._fetch_hist_range", side_effect=[tail, full]) as m:
            st = D.update_hist("t", "hfq", "2026-12-21")
        self.assertEqual(st, "refetched")
        self.assertEqual(m.call_count, 2)
        df = pd.read_parquet(self.dir / "t_hfq.parquet")
        self.assertEqual(float(df[df["date"] == "2026-12-18"]["close"].iloc[0]), 99.0)

    def test_no_new_when_suspended(self):
        empty = _hfq([], [])
        with unittest.mock.patch("core.data.sources._fetch_hist_range", return_value=empty):
            st = D.update_hist("t", "hfq", "2026-12-22")
        self.assertEqual(st, "no_new")
        df = pd.read_parquet(self.dir / "t_hfq.parquet")
        self.assertEqual(len(df), 4)  # 原数据不动

    def test_refetch_when_no_overlap(self):
        # 长期停牌后复牌：取回数据与本地无重叠 → 保守全量重拉
        tail = _hfq(["2026-12-21", "2026-12-22"], [14.0, 15.0])
        full = _hfq(["2026-12-15", "2026-12-22"], [10.0, 15.0])
        with unittest.mock.patch("core.data.sources._fetch_hist_range", side_effect=[tail, full]) as m:
            st = D.update_hist("t", "hfq", "2026-12-22")
        self.assertEqual(st, "refetched")
        self.assertEqual(m.call_count, 2)


class TestSpotFallback(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "spot").mkdir()
        pd.DataFrame({"代码": ["600000"], "名称": ["测试"], "最新价": [10.0], "成交额": [1e8],
                      "总市值": [1e10], "换手率": [1.0], "市盈率-动态": [10.0], "市净率": [1.0]}
                     ).to_parquet(self.dir / "spot" / "spot.parquet", index=False)
        (self.dir / "spot" / "spot.meta.json").write_text(
            json.dumps({"ts": 0, "fetched_at": "2026-12-25T15:00:00", "source": "test", "rows": 1}),
            encoding="utf-8")
        self._cm = paths.override(data=self.dir)
        self._cm.__enter__()

    def tearDown(self):
        self._cm.__exit__(None, None, None)
        self._tmp.cleanup()

    def test_force_failure_falls_back_to_cache(self):
        with unittest.mock.patch.object(ak, "stock_zh_a_spot_em", side_effect=ConnectionError("down")):
            df, meta = D.get_spot(force=True)
        self.assertEqual(len(df), 1)
        self.assertEqual(meta["fetched_at"], "2026-12-25T15:00:00")

    def test_force_failure_without_cache_raises(self):
        (self.dir / "spot" / "spot.parquet").unlink()
        with unittest.mock.patch.object(ak, "stock_zh_a_spot_em", side_effect=ConnectionError("down")):
            with self.assertRaises(ConnectionError):
                D.get_spot(force=True)


if __name__ == "__main__":
    unittest.main()