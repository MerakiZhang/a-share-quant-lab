"""core/config —— 配置与路径的基础层。

- paths  可注入的路径集合（取代散落的模块级路径常量）

依赖方向：本层可被 data / paper / monitor / pipelines 依赖；
core/domain 不得依赖本层（纯函数层约束）。
"""
from core.config import paths  # noqa: F401

__all__ = ["paths"]
