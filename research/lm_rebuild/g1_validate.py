"""lm 重研 G1：生产筛选口径 + 9 个预注册因子的不重叠季末 IC/IR/正率。

- 宇宙：pass_base & 因子非空 & fwd_ret_3m 非空，仅季末月（3/6/9/12）
- headline：行业 plain 中性化；参考：行业+市值五分位双中性
- 达标：|IC|>=0.02 且 对齐IR>=0.3 且 正率>=55%
输出 research/lm_rebuild/g1_results.json
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.factors import neutral_rank  # noqa: E402

# 预注册假设：factor -> lower_better（方向先验锁定，见 PREREG.md）
HYP = {
    "vol_60d": True,
    "turnover_20d": True,
    "momentum_12_1": False,
    "reversal_20d": True,
    "cash_quality_ttm": False,
    "pb": True,
    "pe_ttm": True,
    "roe": False,
    "gross_margin": False,
}
Q = [3, 6, 9, 12]
IC_MIN, IR_MIN, POS_MIN = 0.02, 0.3, 0.55


def ic_series(panel, f, neutral="plain"):
    ics, dates = [], []
    q = panel[panel["date"].dt.month.isin(Q)]
    for t, cs in q.groupby("date"):
        d = cs[[f, "fwd_ret_3m", "industry", "size"]].dropna(subset=[f, "fwd_ret_3m"])
        if len(d) < 30:
            continue
        x = neutral_rank(d, f, "plain")
        if neutral == "dual" and d["size"].notna().sum() >= 30:
            sq = pd.qcut(d["size"].rank(method="first"), 5, labels=False)
            x = x - x.groupby(sq).transform("mean")
        ic = x.corr(d["fwd_ret_3m"].rank())
        if not pd.isna(ic):
            ics.append(ic)
            dates.append(t)
    return pd.Series(ics, index=pd.DatetimeIndex(dates))


def stats_of(s, lb):
    """IC 为原始方向；对齐 IR = 对齐后IC均值/标准差（lower_better 取负）。"""
    aligned = s * (-1 if lb else 1)
    std = aligned.std()
    return {
        "n": int(len(s)),
        "ic_mean": round(float(s.mean()), 4),
        "aligned_ir": round(float(aligned.mean() / std), 3) if std > 0 else None,
        "pos_rate": round(float((aligned > 0).mean()), 3),
        "t_stat": round(float(aligned.mean() / std * np.sqrt(len(s))), 2) if std > 0 else None,
    }


def main():
    panel = pd.read_parquet(HERE / "panel.parquet")
    pb = panel[panel["pass_base"] & panel["fwd_ret_3m"].notna()].copy()
    print(f"[G1] 宇宙行数 {len(pb)}（季末截面 {pb[pb['date'].dt.month.isin(Q)]['date'].nunique()} 期）", flush=True)
    rows, out = [], {}
    for f, lb in HYP.items():
        d = pb[pb[f].notna()]
        s = ic_series(d, f, neutral="plain")
        st = stats_of(s, lb)
        s_dual = ic_series(d, f, neutral="dual")
        st_dual = stats_of(s_dual, lb)
        aligned = s * (-1 if lb else 1)
        st_pass = (abs(st["ic_mean"]) >= IC_MIN) and (st["aligned_ir"] is not None and st["aligned_ir"] >= IR_MIN) \
                  and st["pos_rate"] >= POS_MIN
        st.update({"factor": f, "lower_better": lb, "pass_G1": bool(st_pass),
                   "dual_ic": st_dual["ic_mean"], "dual_ir": st_dual["aligned_ir"]})
        # 五分层（原始因子方向；展示用）
        qp = d[d["date"].dt.month.isin(Q)]
        groups = {g: [] for g in range(1, 6)}
        for t, cs in qp.groupby("date"):
            if len(cs) < 50:
                continue
            lab = pd.qcut(cs[f].rank(method="first"), 5, labels=False) + 1
            for g in groups:
                groups[g].append(cs.loc[lab == g, "fwd_ret_3m"].mean())
        st["quintiles"] = {f"Q{g}": round(float(np.mean(v)) * 100, 2) for g, v in groups.items()}
        # 分年度 IC
        st["yearly_ic"] = {str(y): round(float(v), 4) for y, v in aligned.groupby(aligned.index.year).mean().items()}
        out[f] = st
        rows.append(st)

    df = pd.DataFrame(rows)[["factor", "n", "ic_mean", "aligned_ir", "pos_rate", "t_stat", "pass_G1", "dual_ic", "dual_ir"]]
    print(df.to_string(index=False), flush=True)
    for f, st in out.items():
        print(f"  {f:16s} 分年度对齐IC: {st['yearly_ic']} | 五分层: {st['quintiles']}", flush=True)
    n_pass = int(sum(v["pass_G1"] for v in out.values()))
    g1 = n_pass >= 2
    print(f"\n[G1裁决] 达标 {n_pass}/9 个因子 -> {'PASS' if g1 else 'FAIL'}", flush=True)
    (HERE / "g1_results.json").write_text(json.dumps(
        {"hypotheses": HYP, "results": out, "n_pass": n_pass, "G1_pass": g1},
        ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
