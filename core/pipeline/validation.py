"""因子验证与 walk-forward 选权。

选权门槛（预注册）：|IC| ≥ 0.02 且对齐 IR ≥ 0.3，权重与对齐 IR 成正比，未达标因子不入选。
因子发现期验证可依据各自 PREREG 附加正率（如 ≥0.55）等门槛。
"""
import numpy as np
import pandas as pd

from core.factors import neutral_rank

QUARTER_MONTHS = {3, 6, 9, 12}


def ic_stats(ic_s, lower_better=False):
    aligned = ic_s * (-1 if lower_better else 1)
    std = ic_s.std()
    return {"n": len(ic_s), "ic_mean": float(ic_s.mean()),
            "ir": float(ic_s.mean() / std) if std > 0 else np.nan,
            "pos_rate": float((aligned > 0).mean()),
            "t_stat": float(ic_s.mean() / std * np.sqrt(len(ic_s))) if std > 0 else np.nan}


def factor_ic(panel, col, lower_better=False, quarterly_only=True, horizon="fwd_ret_3m", neutral="plain"):
    ics = []
    for t, cs in panel.groupby("date"):
        if quarterly_only and t.month not in QUARTER_MONTHS:
            continue
        d = cs[[col, horizon, "industry"]].dropna(subset=[col, horizon])
        if len(d) < 30:
            continue
        x = neutral_rank(d, col, neutral) if neutral != "raw" else d[col].rank(pct=True)
        ic = x.corr(d[horizon].rank())
        if not pd.isna(ic):
            ics.append(ic)
    return ic_stats(pd.Series(ics), lower_better), pd.Series(ics)


def train_weights(panel, candidates, train_end, ic_min=0.02, ir_min=0.3):
    """WF选权：不重叠季末采样，|IC|>=ic_min 且对齐IR>=ir_min，权重∝IR。"""
    train = panel[(panel["date"] < train_end) & panel["date"].dt.month.isin(sorted(QUARTER_MONTHS))]
    stats = {}
    for f, lb in candidates.items():
        st, _ = factor_ic(train, f, lb, quarterly_only=True)
        if st["n"] >= 6:
            stats[f] = st
    picked = {f: s for f, s in stats.items()
              if s["ir"] * (-1 if candidates[f] else 1) >= ir_min and abs(s["ic_mean"]) >= ic_min}
    if not picked:
        return None, stats
    aligned = {f: s["ir"] * (-1 if candidates[f] else 1) for f, s in picked.items()}
    tot = sum(aligned.values())
    return {f: aligned[f] / tot for f in picked}, stats
