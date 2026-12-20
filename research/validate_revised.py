"""阶段2收尾：修订权重组合的验证。

基于单因子检验结论修订：
  保留 cash_quality(+) / pb(-) / pe_ttm(-)，全部行业中性化；
  剔除 roe / gross_margin / rev_growth / profit_growth。
持有期检验 1M/3M/6M，并做五分层与分年度稳定性。

注意：权重为样本内选择，最终有效性以阶段3 walk-forward 样本外为准。
输出 output/revised_summary.csv、revised_quintiles.csv
"""
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "output"

REVISED = {"cash_quality": (0.40, False), "pb": (0.35, True), "pe_ttm": (0.25, True)}
HORIZONS = ["fwd_ret_1m", "fwd_ret_3m", "fwd_ret_6m"]
MIN_CS = 30
N_GROUPS = 5


def neutral_rank(cs, col):
    x = cs[col].rank(pct=True)
    ind = cs["industry"].fillna("未知")
    return x - x.groupby(ind).transform("mean")


def main():
    panel = pd.read_parquet(DATA / "panel.parquet")
    scores = pd.Series(0.0, index=panel.index)
    ok = pd.Series(True, index=panel.index)
    for f, (w, lb) in REVISED.items():
        r = pd.Series(np.nan, index=panel.index)
        for t, cs in panel.groupby("date"):
            r.loc[cs.index] = neutral_rank(cs, f)
        if lb:
            r = -r
        scores += w * r.fillna(0)
        ok &= r.notna()
    panel["rev_score"] = scores.where(ok)

    rows = []
    quintile_rows = []
    for h in HORIZONS:
        ics, q_rets, yearly = [], {g: [] for g in range(1, N_GROUPS + 1)}, {}
        for t, cs in panel.groupby("date"):
            d = cs[["rev_score", h]].dropna()
            if len(d) < MIN_CS:
                continue
            ic = d["rev_score"].rank().corr(d[h].rank())
            ics.append(ic)
            yearly.setdefault(t.year, []).append(ic)
            labels = pd.qcut(d["rev_score"].rank(method="first"), N_GROUPS, labels=False) + 1
            for g in range(1, N_GROUPS + 1):
                q_rets[g].append(d.loc[labels == g, h].mean())
        ic_s = pd.Series(ics)
        std = ic_s.std()
        rows.append({
            "horizon": h.replace("fwd_ret_", ""), "n_months": len(ic_s),
            "ic_mean": float(ic_s.mean()), "ir": float(ic_s.mean() / std),
            "ic_pos_rate": float((ic_s > 0).mean()),
            "t_stat": float(ic_s.mean() / std * np.sqrt(len(ic_s))),
            "q1_mean": float(np.mean(q_rets[1])), "q5_mean": float(np.mean(q_rets[5])),
            "spread": float(np.mean(q_rets[5]) - np.mean(q_rets[1])),
        })
        quintile_rows.append({"horizon": h, **{f"q{g}": float(np.mean(q_rets[g])) for g in q_rets}})
        print(f"[{h}] IC={ic_s.mean():+.4f} IR={ic_s.mean()/std:+.2f} "
              f"正率={(ic_s>0).mean()*100:.0f}% t={ic_s.mean()/std*np.sqrt(len(ic_s)):.1f} "
              f"Q5-Q1={np.mean(q_rets[5])-np.mean(q_rets[1]):+.2%}/期", flush=True)
        print("  分年度IC:", {y: round(float(np.mean(v)), 4) for y, v in yearly.items()}, flush=True)
        print("  五分层平均收益:", {f"Q{g}": f"{np.mean(q_rets[g]):+.2%}" for g in q_rets}, flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUT / "revised_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(quintile_rows).to_csv(OUT / "revised_quintiles.csv", index=False, encoding="utf-8-sig")
    panel[["date", "code", "name", "industry", "rev_score"] + HORIZONS].to_parquet(
        DATA / "panel_rev_score.parquet", index=False)
    print(f"[输出] {OUT}/revised_summary.csv、revised_quintiles.csv", flush=True)


if __name__ == "__main__":
    main()