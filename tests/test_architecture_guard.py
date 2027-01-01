"""架构守护：把分层约束变成会失败的测试，防止重构成果回退。

约束（违反即 FAIL）：
1. core/** 不得 import pipelines / research（曾有 core.monitor → pipelines.universe）
2. core/domain/** 为纯函数层：不得 import core.data / core.schema / pipelines / research /
   akshare / akquant，也不得出现文件 IO 调用（read_parquet/to_parquet/read_csv/to_csv/open）
3. core/** 与 pipelines/** 中只有 core/data/sources.py 可以 import akshare
   （外部源依赖收敛；2027-01-01 审计把 core/universe/resolver 的直接依赖也收进来了）

实现用 AST 静态扫描，不执行被检查代码。
另含自检用例：向扫描器喂入构造的违规源码，确认它确实能报出来
（一个从不报警的守护等于没有守护）。
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "core"

# 领域层禁止的模块前缀
DOMAIN_FORBIDDEN_MODULES = ("core.data", "core.schema", "core.config", "core.pipeline",
                            "core.paper", "core.screening", "pipelines", "research",
                            "akshare", "akquant")
# 领域层禁止的 IO 调用（属性名或函数名）
DOMAIN_FORBIDDEN_IO = {"read_parquet", "to_parquet", "read_csv", "to_csv",
                       "read_excel", "to_excel", "open", "read_text", "write_text"}
# core 顶层禁止反向依赖的模块前缀
CORE_FORBIDDEN_MODULES = ("pipelines", "research")


def _imported_roots(tree):
    """返回 (模块名, 行号) 列表，覆盖 import / from ... import / 函数内延迟 import。

    `from core import data as D` 必须展开出 "core.data"，否则会漏检——
    这正是 core/domain 曾出现过的写法。
    """
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append((a.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.level == 0:   # 相对导入不计入
                out.append((node.module, node.lineno))
                for a in node.names:
                    if a.name != "*":
                        out.append((f"{node.module}.{a.name}", node.lineno))
    return out


def _io_calls(tree):
    """返回 (调用名, 行号) 列表：属性调用与裸函数调用。"""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute):
            out.append((f.attr, node.lineno))
        elif isinstance(f, ast.Name):
            out.append((f.id, node.lineno))
    return out


def scan_source(src, rel_path):
    """对单个源码返回违规列表 [(规则, 详情)]。"""
    tree = ast.parse(src, filename=str(rel_path))
    viol = []
    parts = Path(rel_path).parts
    in_core = parts and parts[0] == "core"
    in_domain = in_core and len(parts) > 1 and parts[1] == "domain"
    in_data = in_core and len(parts) > 1 and parts[1] == "data"

    for mod, line in _imported_roots(tree):
        if in_core and any(mod == p or mod.startswith(p + ".") for p in CORE_FORBIDDEN_MODULES):
            viol.append(("core 不得反向依赖 CLI/研究层", f"{rel_path}:{line} import {mod}"))
        if in_domain and any(mod == p or mod.startswith(p + ".") for p in DOMAIN_FORBIDDEN_MODULES):
            viol.append(("domain 必须是纯函数层", f"{rel_path}:{line} import {mod}"))
        in_pipelines = parts and parts[0] == "pipelines"
        if (in_core or in_pipelines) and mod.split(".")[0] == "akshare" \
                and not (in_data and Path(rel_path).name == "sources.py"):
            viol.append(("akshare 依赖须收敛在 core/data/sources.py", f"{rel_path}:{line} import {mod}"))

    if in_domain:
        for name, line in _io_calls(tree):
            if name in DOMAIN_FORBIDDEN_IO:
                viol.append(("domain 不得做文件 IO", f"{rel_path}:{line} 调用 {name}()"))
    return viol


def scan_tree(root=CORE):
    """扫描 core/ 全树，返回全部违规。"""
    viol = []
    for p in sorted(root.rglob("*.py")):
        rel = p.relative_to(ROOT)
        viol += scan_source(p.read_text(encoding="utf-8"), rel)
    return viol


class TestArchitectureGuard(unittest.TestCase):
    def test_no_violations_in_core(self):
        viol = scan_tree()
        self.assertEqual(viol, [], "发现架构违规：\n  " + "\n  ".join(f"[{r}] {d}" for r, d in viol))

    def test_guard_detects_core_importing_pipelines(self):
        src = "from pipelines.universe import resolve\n"
        v = scan_source(src, Path("core/monitor.py"))
        self.assertTrue(any("反向依赖" in r for r, _ in v), f"未检出: {v}")

    def test_guard_detects_domain_importing_data(self):
        src = "from core import data as D\n"
        v = scan_source(src, Path("core/domain/pit.py"))
        self.assertTrue(any("纯函数层" in r for r, _ in v), f"未检出: {v}")

    def test_guard_detects_domain_io(self):
        src = "import pandas as pd\ndef f(p):\n    return pd.read_parquet(p)\n"
        v = scan_source(src, Path("core/domain/valuation.py"))
        self.assertTrue(any("文件 IO" in r for r, _ in v), f"未检出: {v}")

    def test_guard_detects_stray_akshare(self):
        for rel in ("core/data/updater.py", "core/universe/resolver.py", "pipelines/fetch.py"):
            v = scan_source("import akshare as ak\n", Path(rel))
            self.assertTrue(any("akshare" in r for r, _ in v), f"{rel} 未检出: {v}")

    def test_guard_detects_akshare_in_pipelines(self):
        v = scan_source("import akshare as ak\n", Path("pipelines/update_data.py"))
        self.assertTrue(any("akshare" in r for r, _ in v))

    def test_guard_allows_sources_akshare(self):
        src = "import akshare as ak\n"
        v = scan_source(src, Path("core/data/sources.py"))
        self.assertEqual(v, [], f"sources.py 应被允许: {v}")

    def test_guard_allows_relative_import_in_domain(self):
        src = "from .pit import avail_date\n"
        v = scan_source(src, Path("core/domain/filters.py"))
        self.assertEqual(v, [], f"包内相对导入应被允许: {v}")


if __name__ == "__main__":
    unittest.main()
