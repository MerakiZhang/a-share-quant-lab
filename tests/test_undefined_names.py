"""静态检查：捕获「使用了但从未绑定」的名字。

动机：Phase 5 改接线时，`pipelines/update_data.py` 的 main() 里用了 `paths`
却漏了导入——单元测试、行为基线、回归、OpenSpec 四道闸门**都没覆盖**该脚本，
只有手工跑 `--check-only` 才发现。导入检查也查不出（错误在函数体内）。

策略（保守，宁漏勿误报）：
- 收集模块内**任意位置**的所有绑定（import / 赋值 / def / class / 参数 /
  for-with-except-comprehension 目标 / global-nonlocal）
- 只报「作为 Name 读取、且全模块无任何绑定、且非内置名」的名字
- 含 `import *` 的模块跳过（无法静态判定）

不追求完整作用域分析，目标是低成本拦住"漏导入"这一类真实故障。
"""
import ast
import builtins
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# research 也纳入：重构改过其中 6 个模块的导入，曾有漏导入风险
SCAN_DIRS = ("core", "pipelines", "tests", "research")
_BUILTINS = set(dir(builtins)) | {"__name__", "__file__", "__doc__", "__package__", "__spec__"}


def _bound_names(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                out.add(a.asname or a.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            out.update(node.names)
        elif isinstance(node, ast.alias):
            out.add(node.asname or node.name.split(".")[0])
    return out


def _has_star_import(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(a.name == "*" for a in node.names):
                return True
    return False


def undefined_names(src, filename="<src>"):
    """返回 [(名字, 行号)]；含 star import 时返回 None（无法判定）。"""
    tree = ast.parse(src, filename=filename)
    if _has_star_import(tree):
        return None
    bound = _bound_names(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in bound and node.id not in _BUILTINS:
                out.append((node.id, node.lineno))
    return sorted(set(out))


def scan_tree():
    """扫描 SCAN_DIRS，返回 {相对路径: [(名字, 行号)]}（仅含有问题的文件）。"""
    bad = {}
    for d in SCAN_DIRS:
        for p in sorted((ROOT / d).rglob("*.py")):
            rel = str(p.relative_to(ROOT))
            if "__pycache__" in rel:
                continue
            res = undefined_names(p.read_text(encoding="utf-8"), rel)
            if res:
                bad[rel] = res
    return bad


class TestUndefinedNames(unittest.TestCase):
    def test_no_undefined_names(self):
        bad = scan_tree()
        msg = "\n  ".join(f"{f}: {n} @L{ln}" for f, items in bad.items() for n, ln in items)
        self.assertEqual(bad, {}, f"发现未定义的名字（多为漏导入）：\n  {msg}")

    def test_detects_missing_import(self):
        src = ("from pathlib import Path\n"
               "def main():\n"
               "    return paths.current().data\n")
        res = undefined_names(src)
        self.assertEqual([n for n, _ in res], ["paths"])

    def test_allows_builtin_and_local(self):
        src = ("import os\n"
               "def f(a):\n"
               "    b = len(a)\n"
               "    return os.path.join(str(b), a)\n")
        self.assertEqual(undefined_names(src), [])

    def test_allows_comprehension_and_lambda(self):
        src = ("def f(xs):\n"
               "    y = [i for i in xs]\n"
               "    g = lambda z: z + 1\n"
               "    return y, g\n")
        self.assertEqual(undefined_names(src), [])

    def test_skips_star_import(self):
        self.assertIsNone(undefined_names("from os import *\nprint(undefined_thing)\n"))


if __name__ == "__main__":
    unittest.main()
