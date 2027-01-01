"""股票池解析（universe resolution）。

把 `config/pools/*.yaml` 的池定义解析为当日可交易股票清单，并按日存档快照，
作为筛选、研究与模拟盘的统一股票池边界。

依赖方向：core.universe → core.data / core.config（不得反向依赖 pipelines）。
"""
from core.universe.resolver import resolve

__all__ = ["resolve"]
