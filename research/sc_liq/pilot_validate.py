"""sc_liq 试点验证：800只分层样本，6预注册因子，行业+市值双中性，不重叠IC。

严格按 research/sc_liq/PREREG.md 执行：
  - 3月持有、季末不重叠采样为headline
  - 达标：|IC|>=0.02 且对齐IR>=0.3 且正率>55%
  - G1：>=2因子达标才进入全量+回测
输出 pilot_results.json（含逐因子IC/IR/正率/t、双中性对照、G1裁决）
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.factor_library import add_price_volume_factors  # noqa: E402
from core.pipeline import build_panel, QUARTER_MONTHS  # noqa: E402

HYPOTHESES = {  # 预注册：因子 -> lower_better
    "turnover_20d": True,
    "reversal_20d": True,
    "vol_60d": True,
    "cash_quality_ttm": False,
    "pb": True,
    "size": True,
}


def pilot_codes():
    uni = pd.read_parquet(D.universe_path("sc_liq"))
    codes = [c for c in uni["code"]
             if D.market_path(c, "raw").exists() and D.market_path(c, "hfq").exists()]
    return codes


def neutral_ind_size(d, col):
    x = d[col].rank(pct=True)
    ind = d["industry"].fillna("未知")
    x = x - x.groupby(ind).transform("mean")
    if d["size"].notna().sum() >= 30:
        sq = pd.qcut(d["size"].rank(method="first"), 5, labels=False)
        x = x - x.groupby(sq).transform("mean")
    return x


def ic_stats(ics, lb):
    s = pd.Series(ics)
    if len(s) == 0:
        return None
    aligned = s * (-1 if lb else 1)
    std = s.std()
    return {"n": len(s), "ic_mean": round(float(s.mean()), 4),
            "ir": round(float(aligned.mean() / std), 3) if std > 0 else 0.0,
            "pos_rate": round(float((aligned > 0).mean()), 3),
            "t_stat": round(float(s.mean() / std * np.sqrt(len(s))), 2) if std > 0 else 0.0}


def main():
    codes = pilot_codes()
    print(f"[试点] 可用样本 {len(codes)} 只", flush=True)
    panel = build_panel("sc_liq", codes)
    panel = add_price_volume_factors(panel, codes)
    panel.to_parquet(D.panel_path("sc_liq"), index=False)  # 保存含价量因子的完整面板
    panel = panel[panel["fwd_ret_3m"].notna()]
    q = panel[panel["date"].dt.month.isin(sorted(QUARTER_MONTHS))]

    results = {}
    for f, lb in HYPOTHESES.items():
        ics_ind, ics_both = [], []
        for t, cs in q.groupby("date"):
            cols = list(dict.fromkeys([f, "fwd_ret_3m", "industry", "size"]))
            d = cs[cols].dropna(subset=[f, "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x_ind = d[f].rank(pct=True)
            ind = d["industry"].fillna("未知")
            x_ind = x_ind - x_ind.groupby(ind).transform("mean")
            ic1 = x_ind.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic1):
                ics_ind.append(ic1)
            x2 = neutral_ind_size(d, f)
            ic2 = x2.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic2):
                ics_both.append(ic2)
        st_ind = ic_stats(ics_ind, lb)
        st_both = ic_stats(ics_both, lb)
        passed = (st_both and abs(st_both["ic_mean"]) >= 0.02
                  and st_both["ir"] >= 0.3 and st_both["pos_rate"] > 0.55)
        results[f] = {"industry_only": st_ind, "ind_size": st_both, "pass": bool(passed)}
        print(f"{f:<18} 行业中性IC={st_ind['ic_mean'] if st_ind else 'n/a':>8} "
              f"双中性IC={st_both['ic_mean'] if st_both else 'n/a':>8} "
              f"IR={st_both['ir'] if st_both else 'n/a':>6} 正率={st_both['pos_rate'] if st_both else 'n/a':>6} "
              f"-> {'PASS' if passed else 'fail'}", flush=True)

    n_pass = sum(1 for v in results.values() if v["pass"])
    verdict = "G1_PASS_继续全量" if n_pass >= 2 else "G1_FAIL_否决"
    out = {"n_codes": len(codes), "factors": results, "n_pass": n_pass, "verdict": verdict}
    p = ROOT / "research" / "sc_liq" / "pilot_results.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[裁决] 达标因子 {n_pass}/6 -> {verdict}", flush=True)
    print(f"[输出] {p}", flush=True)


if __name__ == "__main__":
    main()