"""实盘筛选（stock screening）。

内部按职责拆为：
- factors   两种模式共用的 TTM 映射与最新时点价量因子
- snapshot  快照模式截面（预览/回归对照）
- asof      asof 模式截面（调仓日 T-1 出信号）
- screen    编排：池 → 截面 → 筛选 → 打分 → Top N

本文件只做 re-export。
"""
from core.screening.screen import screen  # noqa: F401

__all__ = ["screen"]
