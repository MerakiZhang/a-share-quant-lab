"""交易日历：前瞻缓存（调仓窗口判定依赖）。

缓存 7 天；接口失败回退旧缓存并在日志说明，无缓存时返回 None 而不抛异常——
窗口判定不能因日历接口抖动而崩溃。

覆盖要求（data-warehouse 规格）：缓存必须覆盖至今日（含）。新一年日历由交易所
发布，发布前抓取的缓存在 7 天内仍算"新鲜"，但可能未覆盖今日——此时调仓窗口
判定会因 `first_trading_day` 返回 None 而静默跳过当月调仓（2027-01-01 实测）。
因此缓存命中条件为「新鲜 **且** 覆盖充足」，覆盖不足时忽略新鲜度重拉。
"""
import time
from datetime import date

import pandas as pd

from core.data import sources, store


def covers_today(df, today=None):
    """缓存是否覆盖至今日（含）。

    该日历仅用于判断三件事：今天是否交易日、上一交易日、调仓月首个交易日。
    缓存最大日期不早于今日，即保证当月已有交易日记录（`first_trading_day` 可用）
    且历史覆盖到今日（`asof_trading_day` / `prev_trading_day` 正确）。

    刻意不用「覆盖至当月月末」：自然月末若非交易日，完整日历的最大日期会小于
    月末，导致永远误判为覆盖不足而每次重拉。
    """
    if df is None or len(df) == 0:
        return False
    today = today or date.today()
    return pd.to_datetime(df["date"]).max() >= pd.Timestamp(today)


def update_trade_calendar(max_age_days=7, force=False):
    """刷新交易所交易日历缓存（akshare 新浪日历）。失败回退旧缓存，不抛异常。"""
    p = store.trade_calendar_path()
    if p.exists() and not force and time.time() - p.stat().st_mtime < max_age_days * 86400:
        cached = pd.read_parquet(p)
        if covers_today(cached):
            return cached
        print(f"[交易日历] 缓存未覆盖今日（最新 {pd.to_datetime(cached['date']).max().date()}），"
              f"忽略新鲜度重拉", flush=True)
    try:
        df = sources.fetch_trade_calendar_raw()
        out = pd.DataFrame({"date": pd.to_datetime(df.iloc[:, 0])}).dropna().sort_values("date")
        p.parent.mkdir(parents=True, exist_ok=True)
        out.to_parquet(p, index=False)
        return out
    except Exception as e:
        if p.exists():
            print(f"[交易日历] 接口失败（{type(e).__name__}），回退缓存", flush=True)
            return pd.read_parquet(p)
        print(f"[交易日历] 接口失败且无缓存: {type(e).__name__}", flush=True)
        return None


def get_trade_calendar():
    p = store.trade_calendar_path()
    return pd.read_parquet(p)["date"] if p.exists() else None
