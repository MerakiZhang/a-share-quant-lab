"""统一数据仓库（门面）。

内部按职责拆为四个模块：
- store    仓库布局与只读访问（无外部数据源依赖）
- sources  外部数据源适配（唯一依赖 akshare 的地方）
- calendar 交易日历前瞻缓存
- updater  增量续尾、并发调度、指数与分红重建

本文件只做 re-export，保持 `from core import data as D; D.xxx(...)` 的既有调用方式。

注意（补丁语义）：包内跨模块调用一律走模块属性（store.xxx / sources.yyy）。
因此测试要打补丁时必须打在**子模块**上，例如：
    patch("core.data.store.market_path", ...)
    patch("core.data.sources._fetch_hist_range", ...)
打在门面 `core.data.market_path` 上只影响外部调用方，不影响包内。
"""
from core.data.calendar import get_trade_calendar, update_trade_calendar  # noqa: F401
from core.data.sources import (  # noqa: F401
    THROTTLE,
    fetch_hist,
    fetch_retry,
    get_constituents,
    get_fhps,
    get_index,
    get_spot,
    get_yjbb,
)
from core.data.store import (  # noqa: F401
    DATA,
    check_freshness,
    fundamental_path,
    index_path,
    last_local_date,
    load_bars,
    market_path,
    panel_path,
    trade_calendar_path,
    trading_calendar,
    universe_path,
)
from core.data.updater import (  # noqa: F401
    incremental_fetch,
    rebuild_dividends,
    update_hist,
    update_index,
    update_market,
)

__all__ = [
    "DATA", "THROTTLE",
    # store
    "market_path", "fundamental_path", "index_path", "universe_path", "panel_path",
    "trade_calendar_path", "load_bars", "trading_calendar", "last_local_date",
    "check_freshness",
    # sources
    "fetch_retry", "get_spot", "get_yjbb", "get_fhps", "get_index", "get_constituents",
    "fetch_hist",
    # calendar
    "update_trade_calendar", "get_trade_calendar",
    # updater
    "incremental_fetch", "update_hist", "update_market", "update_index", "rebuild_dividends",
]
