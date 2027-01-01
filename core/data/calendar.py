"""交易日历：前瞻缓存（调仓窗口判定依赖）。

缓存 7 天；接口失败回退旧缓存并在日志说明，无缓存时返回 None 而不抛异常——
窗口判定不能因日历接口抖动而崩溃。
"""
import time

import pandas as pd

from core.data import sources, store


def update_trade_calendar(max_age_days=7, force=False):
    """刷新交易所交易日历缓存（akshare 新浪日历）。失败回退旧缓存，不抛异常。"""
    p = store.trade_calendar_path()
    if p.exists() and not force and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return pd.read_parquet(p)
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
