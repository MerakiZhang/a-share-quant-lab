"""阶段2补充：多持有期 + 行业中性化检验。

基本面因子（价值/质量）通常在 3-12 个月持有期才显效，1 个月可能太短；
行业中性化剔除"整个行业同涨同跌"的干扰，看因子在行业内的选股能力。

输出 output/extended_summary.csv：
  因子 × 持有期(1M/3M/6M) × 口径(原始/行业中性) 的 IC均值/IR/正率
运行：python validate_extended.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "output"

FACTORS = {
    "roe": False, "cash_quality": False, "gross_margin": False,
    "rev_growth": False, "profit_growth": False,
    "pe_ttm": True, "pb": True,
}
HORIZONS = ["fwd_ret_1m", "fwd_ret_3m", "fwd_ret_6m"]
MIN_CS = 30


def ic_stats(ic_s, expected_sign):
    aligned = ic_s * expected_sign
    n = len(ic_s)
    std = ic_s.std()
    return {
        "n_months": n,
        "ic_mean": float(ic_s.mean()),
        "ir": float(ic_s.mean() / std) if std > 0 else np.nan,
        "ic_pos_rate": float((aligned > 0).mean()),
        "t_stat": float(ic_s.mean() / std * np.sqrt(n)) if std > 0 else np.nan,
    }


def main():
    panel = pd.read_parquet(DATA / "panel.parquet")
    rows = []
    for f, lb in FACTORS.items():
        sign = -1 if lb else 1
        for h in HORIZONS:
            for neutral in [False, True]:
                ics = []
                for t, cs in panel.groupby("date"):
                    d = cs[[f, h, "industry"]].dropna(subset=[f, h])
                    if len(d) < MIN_CS:
                        continue
                    x = d[f].rank(pct=True)
                    if neutral:
                        ind = d["industry"].fillna("未知")
                        x = x - x.groupby(ind).transform("mean")
                    y = d[h].rank()
                    ic = x.corr(y)
                    if not pd.isna(ic):
                        ics.append(ic)
                if not ics:
                    continue
                s = ic_stats(pd.Series(ics), sign)
                s.update({"factor": f, "horizon": h.replace("fwd_ret_", ""),
                          "neutral": "行业中性" if neutral else "原始"})
                rows.append(s)
    df = pd.DataFrame(rows)[["factor", "horizon", "neutral", "n_months",
                             "ic_mean", "ir", "ic_pos_rate", "t_stat"]]
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "extended_summary.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 160)
    print(df.round(4).to_string(index=False))


if __name__ == "__main__":
    main()