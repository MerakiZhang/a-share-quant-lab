"""研究面板规范重建入口：基础面板 → 小盘价量列 → 30因子扩展库 → 合并列回面板。

为何需要（2026-12-26 第三轮审核修复）：
- monitor 对 lm_liq_v1 需要 amihud_20d / amount_20d 等扩展因子列；直接 build_panel 只有基础列，
  重建后面板缺列 → 监测崩溃。本脚本把"扩展因子库 + 合列"脚本化，保证重建后列齐全。
- 同时用"当前池成员"重建（修复 sc 面板缺 169 只新入池股票的问题；此前面板只有旧 2868 只）。

用法：
  python pipelines/rebuild_panel.py               # 两池全量重建
  python pipelines/rebuild_panel.py --pool sc_liq # 只重建某池
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.factor_library import add_price_volume_factors, compute_extended_factors  # noqa: E402
from core.pipeline import build_panel  # noqa: E402
from core.universe import resolve  # noqa: E402

POOLS = {"lm300500": "lm_value_v3", "sc_liq": "sc_lowturn_v1"}
# 研究产物输出位置由调用方（管道）决定，core 不感知 research/ 目录
FACTOR_OUT = ROOT / "research" / "factor_hunt"


def rebuild(pool, rule_id):
    df = resolve(pool, save=False)
    codes = sorted(c for c in df["code"].astype(str)
                   if D.market_path(c, "raw").exists() and D.market_path(c, "hfq").exists())
    print(f"[重建:{pool}] 当前池 {len(df)} 只，有日线 {len(codes)} 只", flush=True)
    panel = build_panel(pool, codes)
    if pool == "sc_liq":
        panel = add_price_volume_factors(panel, codes)
    p = D.panel_path(pool)
    p.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(p, index=False)

    fac = compute_extended_factors(pool, rule_id,
                                   out_path=FACTOR_OUT / f"{pool}_factors.parquet")
    extra = [c for c in fac.columns if c not in panel.columns]
    if extra:
        panel = panel.merge(fac[["date", "code"] + extra], on=["date", "code"], how="left")
    panel.to_parquet(p, index=False)
    print(f"[重建:{pool}] 面板 {panel.shape} | 代码 {panel['code'].nunique()} | "
          f"{panel['date'].min().date()} ~ {panel['date'].max().date()} | 扩展列 {len(extra)}", flush=True)
    return panel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=None, choices=list(POOLS))
    args = ap.parse_args()
    for pool, rule in POOLS.items():
        if args.pool and pool != args.pool:
            continue
        rebuild(pool, rule)


if __name__ == "__main__":
    main()
