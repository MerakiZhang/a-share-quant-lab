"""年度权重重选（协议化）：按 core.pipeline.train_weights 重算规则权重，产出建议稿供人工采纳。

背景：PREREG 承诺"每年1月按协议重选权重"但此前无落地脚本，生产权重为静态数字。
本脚本只产"建议稿"（reports/reweight_<rule>_<date>.json），不改 config/rules/*.yaml——
权重变更属规则变更，需人工审核后落盘、重跑回归并记录。

用法：
  python pipelines/reweight.py --rule sc_lowturn_v1                       # 训练窗截至今年1月1日
  python pipelines/reweight.py --rule lm_value_v3 --train-end 2027-01-01
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.pipeline import QUARTER_MONTHS, factor_ic, train_weights  # noqa: E402
from core.filters import apply_filters  # noqa: E402
from core.schema import load_rule  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rule", required=True)
    ap.add_argument("--pool", default=None, help="缺省取规则 pool_compat 第一个")
    ap.add_argument("--train-end", default=None, help="训练窗截止（不含），缺省=今年1月1日")
    args = ap.parse_args()

    rule = load_rule(args.rule)
    pool = args.pool or (rule.pool_compat[0] if rule.pool_compat else None)
    if not pool:
        raise SystemExit("规则未声明 pool_compat，请用 --pool 指定")
    p = D.panel_path(pool)
    if not p.exists():
        raise SystemExit(f"缺少面板 {p}，请先重建面板（core.pipeline.build_panel）")
    panel = pd.read_parquet(p)
    train_end = pd.Timestamp(args.train_end or f"{date.today().year}-01-01")

    # 与生产同筛选口径（core.filters）后再算 IC/选权（2026-12-26 审计修复）
    d = panel.copy()
    if "amount" not in d:
        d["amount"] = d["size"] * d["turnover"] / 100.0
    if "market_cap" not in d:
        d["market_cap"] = d["size"]
    try:
        panel = apply_filters(d, rule.filters, rule.factors)
    except KeyError:
        panel = d
    print(f"[重选:{args.rule}] 筛选后行数 {len(panel)}/{len(d)}（与生产screen同口径）", flush=True)

    candidates = {f: (f in rule.lower_better) for f in rule.factors}
    weights, stats = train_weights(panel, candidates, train_end)
    print(f"[重选:{args.rule}] 训练窗 < {train_end.date()}（面板至 {panel['date'].max().date()}）")
    for f in candidates:
        st = stats.get(f)
        cur = rule.factors.get(f)
        if st:
            aligned_ir = st['ir'] * (-1 if candidates[f] else 1)
            print(f"  {f:18s} IC {st['ic_mean']:+.4f} 对齐IR {aligned_ir:+.3f} 当前权重 {cur:.3f}")
        else:
            print(f"  {f:18s} 数据不足 当前权重 {cur:.3f}")
    print("  建议权重:", {k: round(v, 3) for k, v in (weights or {}).items()} if weights else "无因子达标（不重选）")

    out = ROOT / "reports" / f"reweight_{args.rule}_{date.today().strftime('%Y%m%d')}.json"
    out.write_text(json.dumps({
        "rule": args.rule, "pool": pool, "train_end": str(train_end.date()),
        "panel_max_date": str(panel["date"].max().date()),
        "current_weights": rule.factors,
        "proposed_weights": {k: round(v, 4) for k, v in weights.items()} if weights else None,
        "factor_stats": {f: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items()}
                         for f, s in stats.items()},
        "note": "建议稿，未自动改配置；采纳须人工审核 + 回归验证 + 记录裁决",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("  已写:", out)


if __name__ == "__main__":
    main()
