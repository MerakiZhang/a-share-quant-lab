"""数据仓库布局与只读访问（不依赖任何外部数据源）。

职责：统一路径约定 + 本地 parquet 读取 + 新鲜度只读检查。
不发起网络请求，因此可安全用于 `--check-only` 与测试。

路径解析走 `core.config.paths`（调用时读取），测试用 `paths.override(data=...)`
隔离 IO，无需改模块常量。

包内其它模块一律通过 `store.xxx(...)` 模块属性调用本模块，
以保证测试补丁（patch store.market_path 等）对全包生效。
"""
import pandas as pd

from core.config import paths

# raw 用中文列名（未复权：日期/收盘/换手率），hfq/hfq_tax 用英文列名（date/OHLCV）。
# 该差异在 store 内集中处理，避免泄漏到每个消费点。
_DATE_COL = {"raw": "日期"}
_CLOSE_COL = {"raw": "收盘"}


def _date_col(kind):
    return _DATE_COL.get(kind, "date")


def _close_col(kind):
    return _CLOSE_COL.get(kind, "close")


# ---------- 路径 ----------
def market_path(code, kind):
    return paths.current().data / "market" / code / f"{kind}.parquet"


def fundamental_path(name):
    return paths.current().data / "fundamentals" / f"{name}.parquet"


def index_path(code):
    return paths.current().data / "index" / f"{code}.parquet"


def universe_path(pool_id, date=None):
    d = paths.current().data / "universe" / pool_id
    if date:
        return d / f"{date}.parquet"
    files = sorted(d.glob("*.parquet"))
    return files[-1] if files else None


def panel_path(pool_id):
    return paths.current().data / "panels" / pool_id / "panel.parquet"


def trade_calendar_path():
    return paths.current().data / "calendar" / "trade_dates.parquet"


# ---------- 读取 ----------
def load_bars(codes, kind="hfq"):
    bars = {}
    for c in codes:
        p = market_path(c, kind)
        if not p.exists():
            continue
        df = pd.read_parquet(p)
        if kind == "raw":
            bars[c] = df
        else:
            df = df.rename(columns=str.lower)
            if len(df) >= 100:
                bars[c] = df[["date", "open", "high", "low", "close", "volume"]]
    return bars


def trading_calendar(bars):
    all_dates = set()
    for df in bars.values():
        all_dates.update(df["date"].tolist())
    return pd.DatetimeIndex(sorted(all_dates))


def last_local_date(code, kind):
    p = market_path(code, kind)
    if not p.exists():
        return None
    dc = _date_col(kind)
    return pd.to_datetime(pd.read_parquet(p, columns=[dc])[dc]).max()


def check_freshness(codes, kinds=("raw", "hfq"), target_date=None):
    """只读检查：各 kind 的本地最新日期分布与落后 target 的数量。"""
    from collections import Counter
    rep = {}
    for k in kinds:
        cnt, stale = Counter(), []
        for c in codes:
            last = last_local_date(c, k)
            if last is None:
                cnt["missing"] += 1
                stale.append(c)
                continue
            cnt[str(last.date())] += 1
            if target_date is not None and last < pd.Timestamp(target_date):
                stale.append(c)
        rep[k] = {"top_last_dates": dict(cnt.most_common(5)),
                  "stale_count": len(stale), "stale_codes": stale}
    return rep
