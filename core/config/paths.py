"""路径解析：可注入的 Paths，取代散落的模块级路径常量。

原先路径常量分散在 core/schema（DATA）、core/paper/state（PORT_DIR）、
core/monitor、core/screening/screen 与多个 pipelines 中，测试只能靠
**改模块全局变量**来隔离 IO——脆弱且与执行顺序耦合。

现统一为 Paths 实例 + override() 上下文管理器：
    from core.config import paths
    with paths.override(portfolios=tmp):
        ...   # 期间所有路径解析走临时目录，退出自动还原

依赖方向：core.config 属基础层，可被 data / paper / monitor / pipelines 依赖；
core/domain 禁止依赖本层（由 tests/test_architecture_guard.py 强制）。
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True)
class Paths:
    root: Path
    data: Path
    config: Path
    portfolios: Path
    reports: Path

    @classmethod
    def from_root(cls, root):
        root = Path(root)
        return cls(root=root, data=root / "data", config=root / "config",
                   portfolios=root / "portfolios", reports=root / "reports")


_active = Paths.from_root(_PROJECT_ROOT)


def current():
    """当前生效的路径集合。路径函数必须在调用时读取（不得在导入期捕获）。"""
    return _active


def default():
    return Paths.from_root(_PROJECT_ROOT)


@contextmanager
def override(**kwargs):
    """临时覆盖路径字段（data / config / portfolios / reports / root），退出自动还原。"""
    global _active
    prev = _active
    _active = replace(prev, **kwargs)
    try:
        yield _active
    finally:
        _active = prev
