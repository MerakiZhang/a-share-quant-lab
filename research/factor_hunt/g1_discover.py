"""因子库发现期检验（2019-01 ~ 2022-12）：30 个预注册因子的 IC/IR/正率。

headline：季末不重叠 3 月持有 IC（行业中性）；参考：月度非重叠 1 月持有 IC。
达标：|IC|≥0.02 且 对齐IR≥0.3 且 正率≥0.55。
输出 research/factor_hunt/discovery_{pool}.json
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

# 方向：True=lower_better（与 PREREG 一致）
HYP = {
    "rev_5d": True, "rev_20d": True, "rev_60d": True,
    "mom_3_1": False, "mom_6_1": False, "mom_12_1": False,
    "vol_20d": True, "vol_60d": True, "vol_120d": True, "downside_vol_60d": True,
    "max_ret_20d": True, "turnover_5d": True, "turnover_20d": True, "turnover_60d": True,
    "turnover_trend": True, "amount_20d": True, "amihud_20d": False,
    "high_52w": False, "skew_60d": True, "ln_size": True,
    "roe": False, "roe_ttm": False, "gross_margin": False, "cash_quality_ttm": False,
    "pb": True, "pe_ttm": True, "rev_growth": False, "profit_growth": False,
    "eps_ttm_growth": False, "div_yield_ttm": False,
}
Q = [3, 6, 9, 12]
IC_MIN, IR_MIN, POS_MIN = 0.02, 0.3, 0.55
DISCOVERY_END = pd.Timestamp("2023-01-01")


def ic_stats(panel, f, lb, horizon="fwd_ret_3m", monthly_only=False):
    ics = []
    q = panel[panel["date"] < DISCOVERY_END]
    if monthly_only:
        q = q  # 全部月末（面板本身月频）
    else:
        q = q[q["date"].dt.month.isin(Q)]
    for t, cs in q.groupby("date"):
        d = cs[[f, horizon, "industry"]].dropna(subset=[f, horizon])
        if len(d) < 30:
            continue
        x = neutral_rank(d, f, "plain")
        ic = x.corr(d[horizon].rank())
        if not pd.isna(ic):
            ics.append(ic)
    if not ics:
        return None
    s = pd.Series(ics)
    aligned = s * (-1 if lb else 1)
    std = aligned.std()
    ir = float(aligned.mean() / std) if std > 0 else 0.0
    return {"n": int(len(s)), "ic_mean": round(float(s.mean()), 4),
            "aligned_ir": round(ir, 3),
            "pos_rate": round(float((aligned > 0).mean()), 3),
            "t_stat": round(float(aligned.mean() / std * np.sqrt(len(s))), 2) if std > 0 else None}


def main():
    all_out = {}
    for pool in ["lm300500", "sc_liq"]:
        pf = pd.read_parquet(HERE / f"{pool}_factors.parquet")
        pb = pf[pf["pass_base"] & pf["fwd_ret_3m"].notna()]
        rows, out = [], {}
        for f, lb in HYP.items():
            d = pb[pb[f].notna()]
            s3 = ic_stats(d, f, lb, horizon="fwd_ret_3m")
            s1 = ic_stats(d, f, lb, horizon="fwd_ret_1m", monthly_only=True)
            if s3 is None:
                continue
            ok = (abs(s3["ic_mean"]) >= IC_MIN and s3["aligned_ir"] >= IR_MIN and s3["pos_rate"] >= POS_MIN)
            out[f] = {"lower_better": lb, "quarterly": s3, "monthly1m": s1,
                      "pass_discovery": bool(ok)}
            rows.append({"factor": f, "lb": lb, "n": s3["n"], "IC3m": s3["ic_mean"], "IR3m": s3["aligned_ir"],
                         "pos3m": s3["pos_rate"], "IC1m": (s1 or {}).get("ic_mean"),
                         "IR1m": (s1 or {}).get("aligned_ir"), "pass": ok})
        df = pd.DataFrame(rows).sort_values("IR3m", ascending=False)
        print(f"\n===== {pool} 发现期(2019-2022) 因子IC =====", flush=True)
        print(df.to_string(index=False), flush=True)
        npass = int(df["pass"].sum())
        print(f"[{pool}] 发现期达标 {npass}/{len(df)}", flush=True)
        (HERE / f"discovery_{pool}.json").write_text(json.dumps(
            {"hypotheses": HYP, "results": out, "n_pass": npass}, ensure_ascii=False, indent=2), encoding="utf-8")
        all_out[pool] = npass


if __name__ == "__main__":
    main()
