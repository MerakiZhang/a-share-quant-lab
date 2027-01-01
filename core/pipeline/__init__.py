"""研究/回测流水线（门面）。

内部按职责拆为三个模块：
- panel       PIT 面板构建（月末截面 × 法定披露截止日）
- validation  因子 IC/IR 验证与 walk-forward 选权
- backtest    调度生成 + akquant 适配 + 绩效（回测引擎依赖收敛于此）

本文件只做 re-export，保持 `from core import pipeline as PL; PL.xxx(...)` 的既有调用方式。
另 re-export core.domain 的 avail_date / latest_report_date / limit_up_closed，
兼容既有 `from core.pipeline import ...` 调用点（research 与 tests）。
"""
from core.domain.limits import limit_up_closed  # noqa: F401
from core.domain.pit import avail_date, latest_report_date  # noqa: F401
from core.pipeline.backtest import (  # noqa: F401
    build_schedule,
    load_raw_close,
    make_strategy_cls,
    perf,
    run_backtest,
)
from core.pipeline.panel import _num, build_panel, quarter_ends  # noqa: F401
from core.pipeline.validation import QUARTER_MONTHS, factor_ic, ic_stats, train_weights  # noqa: F401

__all__ = [
    # domain re-export（兼容）
    "avail_date", "latest_report_date", "limit_up_closed",
    # panel
    "quarter_ends", "_num", "build_panel",
    # validation
    "QUARTER_MONTHS", "ic_stats", "factor_ic", "train_weights",
    # backtest
    "load_raw_close", "build_schedule", "make_strategy_cls", "run_backtest", "perf",
]
