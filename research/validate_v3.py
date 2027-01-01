"""批次A4：v3 因子验证（TTM现金含量 + 金融股区分 + 不重叠显著性）。

headline 显著性用季末不重叠采样（3月持有）；月度重叠口径仅作参考。
金融股（银行/证券/保险）：现金含量因子不适用，仅用 PB/PE 打分（权重重归一）。
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "output"
ROOT = BASE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core import data as D  # noqa: E402
from core.domain.filters import apply_panel_filters  # noqa: E402
from core.schema import load_rule  # noqa: E402

RULE_V3 = load_rule("lm_value_v3")  # 筛选口径与生产一致

FACTORS = {"cash_quality_ttm": False, "pb": True, "pe_ttm": True}
WEIGHTS = {"cash_quality_ttm": (0.40, False), "pb": (0.35, True), "pe_ttm": (0.25, True)}
FIN_PATTERN = "银行|证券|保险"
MIN_CS = 30


def neutral_rank(cs, col, shrink_k=None):
    """行业中性化。默认 plain（因子级 IR/t 更优，预注册判据）；
    shrink_k 给定时启用小行业收缩（结构性修复备选，经检验未改善因子IR，留档）。"""
    x = cs[col].rank(pct=True)
    ind = cs["industry"].fillna("未知")
    if shrink_k is None:
        return x - x.groupby(ind).transform("mean")
    g = x.groupby(ind)
    n = g.transform("count")
    mean = g.transform("mean")
    lam = n / (n + shrink_k)
    return x - lam * (mean - x.mean())


def neutral_rank_plain(cs, col):
    x = cs[col].rank(pct=True)
    ind = cs["industry"].fillna("未知")
    return x - x.groupby(ind).transform("mean")


def composite(cs, weights=WEIGHTS):
    fin = cs["industry"].fillna("").str.contains(FIN_PATTERN)
    scores = pd.Series(0.0, index=cs.index)
    wsum = pd.Series(0.0, index=cs.index)
    total_w = sum(w for w, _ in weights.values())
    for f, (w, lb) in weights.items():
        x = neutral_rank(cs, f)
        contrib = w * (-x if lb else x)
        if f.startswith("cash_quality"):
            contrib = contrib.where(~fin, 0.0)
            wsum += pd.Series(w, index=cs.index).where(~fin, 0.0)
        else:
            wsum += w
        scores += contrib
    return scores / wsum.replace(0, np.nan) * total_w


def ic_series(panel, factor_col, quarterly_only=False, lower_better=False):
    ics, dates = [], []
    for t, cs in panel.groupby("date"):
        if quarterly_only and t.month not in (3, 6, 9, 12):
            continue
        d = cs[[factor_col, "fwd_ret_3m"]].dropna()
        if len(d) < MIN_CS:
            continue
        ic = d[factor_col].rank().corr(d["fwd_ret_3m"].rank())
        if not pd.isna(ic):
            ics.append(ic)
            dates.append(t)
    s = pd.Series(ics, index=pd.DatetimeIndex(dates))
    aligned = s * (-1 if lower_better else 1)
    std = s.std()
    return {
        "n": len(s), "ic_mean": float(s.mean()),
        "ir": float(s.mean() / std) if std > 0 else np.nan,
        "pos_rate": float((aligned > 0).mean()),
        "t_stat": float(s.mean() / std * np.sqrt(len(s))) if std > 0 else np.nan,
    }, s


def main():
    panel = pd.read_parquet(D.panel_path("lm300500"))  # 仓库面板（含 size，2026-12-26起统一到 data/ 源）
    panel = panel[panel["fwd_ret_3m"].notna()]
    n0 = len(panel)
    panel = pd.concat([apply_panel_filters(cs, RULE_V3) for _, cs in panel.groupby("date")],
                      ignore_index=True)
    print(f"[v3筛选对齐] 应用生产筛选(pe<=60/pb<=10/流动性/市值) 面板行数 {n0} -> {len(panel)}", flush=True)
    panel["composite"] = np.nan
    for t, cs in panel.groupby("date"):
        d = cs.dropna(subset=list(WEIGHTS))
        if len(d) >= MIN_CS:
            panel.loc[d.index, "composite"] = composite(d)

    rows = []
    for f, lb in FACTORS.items():
        for label, qonly in [("不重叠(季末)", True), ("月度重叠", False)]:
            st, _ = ic_series(panel, f, quarterly_only=qonly, lower_better=lb)
            st.update({"factor": f, "口径": label})
            rows.append(st)
    for label, qonly in [("不重叠(季末)", True), ("月度重叠", False)]:
        st, ic_s = ic_series(panel.dropna(subset=["composite"]), "composite", quarterly_only=qonly)
        st.update({"factor": "composite_v3", "口径": label})
        rows.append(st)
        if qonly:
            yearly = {str(y): round(float(v), 4) for y, v in ic_s.groupby(ic_s.index.year).mean().items()}
            print("[v3综合] 不重叠分年度IC:", yearly, flush=True)
    df = pd.DataFrame(rows)[["factor", "口径", "n", "ic_mean", "ir", "pos_rate", "t_stat"]]
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "v3_factor_summary.csv", index=False, encoding="utf-8-sig")
    print(df.round(4).to_string(index=False), flush=True)

    # 五分层（不重叠季末，3月持有）
    q = panel[panel["date"].dt.month.isin([3, 6, 9, 12])].dropna(subset=["composite"])
    groups = {g: [] for g in range(1, 6)}
    for t, cs in q.groupby("date"):
        if len(cs) < MIN_CS:
            continue
        labels = pd.qcut(cs["composite"].rank(method="first"), 5, labels=False) + 1
        for g in groups:
            groups[g].append(cs.loc[labels == g, "fwd_ret_3m"].mean())
    print("[v3综合] 五分层平均3月收益:", {f"Q{g}": f"{np.mean(v)*100:+.2f}%" for g, v in groups.items()}, flush=True)
    (OUT / "v3_validation.json").write_text(json.dumps(
        {"summary": rows, "quintiles": {str(g): float(np.mean(v)) for g, v in groups.items()}},
        ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()