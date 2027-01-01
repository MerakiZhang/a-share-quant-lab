"""实盘筛选 CLI（薄壳）：实现已收敛到 `core/screening/`。

保留 `screen` 的 re-export 以兼容既有 `from pipelines.screen import screen` 调用点
（run_daily / regression_lm / 基线）。新代码请用 `from core.screening import screen`。

用法：
  python pipelines/screen.py --pool sc_liq --rule sc_lowturn_v1
  python pipelines/screen.py --pool sc_liq --rule sc_lowturn_v1 --asof 2026-12-31
"""
from core.screening import screen  # noqa: F401

__all__ = ["screen"]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True)
    ap.add_argument("--rule", required=True)
    ap.add_argument("--base-rule", default=None)
    ap.add_argument("--asof", default=None, help="信号数据截止日 YYYY-MM-DD（缺省=最新快照）")
    a = ap.parse_args()
    screen(a.pool, a.rule, a.base_rule, asof_date=a.asof)
