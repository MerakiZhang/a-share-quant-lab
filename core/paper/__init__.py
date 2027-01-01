"""模拟盘（paper portfolio）：虚拟资金按规则运行的组合状态机。

内部按职责拆为五个模块：
- state      状态与净值持久化（PORT_DIR 可重定向，测试隔离 IO）
- window     交易日历与调仓窗口纪律
- dividends  除息入账（幂等，10% 红利税）
- broker     涨停判定与差额调仓撮合（含完整成本）
- valuation  逐日净值与停牌兜底

本文件只做 re-export，保持 `from core import paper as P; P.xxx(...)` 的调用方式。

注意（补丁语义）：包内跨模块调用一律走模块属性（st.save_state / dividends.credit_dividends）。
测试重定向 PORT_DIR 必须打在 `core.paper.state.PORT_DIR` 上。
"""
from core.paper.broker import do_rebalance, limit_up_codes  # noqa: F401
from core.paper.dividends import DIV_TAX, credit_dividends, infer_since_date  # noqa: F401
from core.paper.state import (  # noqa: F401
    PORT_DIR,
    init_state,
    load_state,
    migrate_legacy,
    nav_path,
    save_state,
    state_path,
)
from core.paper.valuation import last_raw_close, mark_to_market  # noqa: F401
from core.paper.window import (  # noqa: F401
    REBALANCE_MONTHS,
    asof_trading_day,
    first_trading_day,
    prev_trading_day,
    rebalance_status,
    trading_calendar,
)

__all__ = [
    "PORT_DIR", "REBALANCE_MONTHS", "DIV_TAX",
    "state_path", "nav_path", "load_state", "save_state", "init_state", "migrate_legacy",
    "trading_calendar", "asof_trading_day", "prev_trading_day", "first_trading_day",
    "rebalance_status",
    "credit_dividends", "infer_since_date",
    "limit_up_codes", "do_rebalance",
    "last_raw_close", "mark_to_market",
]
