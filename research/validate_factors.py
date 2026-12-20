"""阶段2：因子有效性验证。

对 panel.parquet 逐因子计算：
  - Rank IC 序列（Spearman：因子值 vs 下月收益）
  - IC 均值 / IR / IC 正率 / t 值
  - 五分层组合收益（单调性 + 多空差价）
  - 分年度 IC
  - 因子间截面相关性
  - 现行筛选器权重的综合得分检验

输出：output/factor_summary.csv、quintile_returns.csv、ic_series.csv、
      factor_corr.csv、validation_summary.json
运行：python validate_factors.py
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "output"

# 与 screener/config.py 保持一致；lower_is_better 的因子 IC 期望为负
FACTORS = {
    "roe": False,
    "cash_quality": False,
    "gross_margin": False,
    "rev_growth": False,
    "profit_growth": False,
    "pe_ttm": True,
    "pb": True,
}
WEIGHTS = {
    "roe": 0.20, "cash_quality": 0.10, "gross_margin": 0.05,
    "rev_growth": 0.15, "profit_growth": 0.15,
    "pe_ttm": 0.20, "pb": 0.15,
}
MIN_CROSS_SECTION = 30
N_GROUPS = 5


def spearman(a, b):
    return a.rank().corr(b.rank())


def analyze_factor(panel, factor, lower_better):
    ics, dates = [], []
    quintile_rets = {g: [] for g in range(1, N_GROUPS + 1)}
    yearly = {}
    for t, cs in panel.groupby("date"):
        d = cs[[factor, "fwd_ret_1m"]].dropna()
        if len(d) < MIN_CROSS_SECTION:
            continue
        ic = spearman(d[factor], d["fwd_ret_1m"])
        if pd.isna(ic):
            continue
        ics.append(ic)
        dates.append(t)
        yearly.setdefault(t.year, []).append(ic)
        labels = pd.qcut(d[factor].rank(method="first"), N_GROUPS, labels=False) + 1
        for g in range(1, N_GROUPS + 1):
            quintile_rets[g].append(d.loc[labels == g, "fwd_ret_1m"].mean())

    ic_s = pd.Series(ics, index=pd.DatetimeIndex(dates))
    expected_sign = -1 if lower_better else 1
    aligned = ic_s * expected_sign
    n = len(ic_s)
    summary = {
        "factor": factor,
        "direction": "lower_better" if lower_better else "higher_better",
        "n_months": n,
        "ic_mean": float(ic_s.mean()),
        "ic_std": float(ic_s.std()),
        "ir": float(ic_s.mean() / ic_s.std()) if ic_s.std() > 0 else np.nan,
        "ic_pos_rate": float((aligned > 0).mean()),
        "t_stat": float(ic_s.mean() / ic_s.std() * np.sqrt(n)) if ic_s.std() > 0 else np.nan,
    }
    qdf = pd.DataFrame(quintile_rets, index=ic_s.index)
    qmean = qdf.mean()
    summary["q1_mean_m"] = float(qmean[1])
    summary["q5_mean_m"] = float(qmean[N_GROUPS])
    summary["spread_m"] = float(qmean[N_GROUPS] - qmean[1])
    mono = qmean.values if not lower_better else qmean.values[::-1]
    summary["monotonic"] = bool(all(np.diff(mono) >= -0.0005))
    verdict = (
        "保留" if (abs(summary["ic_mean"]) > 0.03 and abs(summary["ir"]) > 0.5
                   and summary["ic_pos_rate"] > 0.55)
        else "观察" if abs(summary["ic_mean"]) > 0.02 else "剔除候选"
    )
    summary["verdict"] = verdict
    yearly_ic = {str(y): float(np.mean(v)) for y, v in yearly.items()}
    return summary, ic_s, qdf, yearly_ic


def main():
    panel = pd.read_parquet(DATA / "panel.parquet")
    panel = panel[panel["fwd_ret_1m"].notna()]
    OUT.mkdir(parents=True, exist_ok=True)

    summaries, ic_all, q_all, yearly_all = [], {}, {}, {}
    for f, lb in FACTORS.items():
        s, ic_s, qdf, yi = analyze_factor(panel, f, lb)
        summaries.append(s)
        ic_all[f] = ic_s
        q_all[f] = qdf.mean()
        yearly_all[f] = yi
        print(f"{f:<14} IC={s['ic_mean']:+.4f} IR={s['ir']:+.2f} "
              f"正率={s['ic_pos_rate']*100:.0f}% 多空差={s['spread_m']*100:+.2f}%/月 "
              f"单调={'是' if s['monotonic'] else '否'} -> {s['verdict']}", flush=True)

    # 综合得分（现行权重，截面百分位排名）
    scores = pd.Series(0.0, index=panel.index)
    for f, w in WEIGHTS.items():
        r = panel.groupby("date")[f].rank(pct=True)
        if FACTORS[f]:
            r = 1 - r
        scores += w * r.fillna(0)
    panel["composite"] = scores
    s, ic_s, qdf, yi = analyze_factor(panel, "composite", False)
    summaries.append(s)
    ic_all["composite"] = ic_s
    q_all["composite"] = qdf.mean()
    yearly_all["composite"] = yi
    print(f"{'composite':<14} IC={s['ic_mean']:+.4f} IR={s['ir']:+.2f} "
          f"正率={s['ic_pos_rate']*100:.0f}% 多空差={s['spread_m']*100:+.2f}%/月 -> {s['verdict']}", flush=True)

    # 因子相关性（逐月截面 Spearman 相关取均值）
    corr_acc = {}
    for t, cs in panel.groupby("date"):
        d = cs[list(FACTORS)].dropna()
        if len(d) < MIN_CROSS_SECTION:
            continue
        c = d.rank().corr()
        for a in FACTORS:
            for b in FACTORS:
                if a < b:
                    corr_acc.setdefault((a, b), []).append(c.loc[a, b])
    corr_df = pd.DataFrame(
        [{"factor_a": a, "factor_b": b, "mean_corr": float(np.mean(v))}
         for (a, b), v in corr_acc.items()]
    ).sort_values("mean_corr", key=abs, ascending=False)

    pd.DataFrame(summaries).to_csv(OUT / "factor_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(ic_all).to_csv(OUT / "ic_series.csv", encoding="utf-8-sig")
    pd.DataFrame(q_all).to_csv(OUT / "quintile_returns.csv", encoding="utf-8-sig")
    corr_df.to_csv(OUT / "factor_corr.csv", index=False, encoding="utf-8-sig")
    (OUT / "validation_summary.json").write_text(
        json.dumps({"factors": summaries, "yearly_ic": yearly_all},
                   ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n[输出] {OUT}/factor_summary.csv 等 5 个文件", flush=True)
    print("\n分年度 IC（综合得分）:", json.dumps(yearly_all["composite"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()