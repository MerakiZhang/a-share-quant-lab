"""批次B：小行业收缩对照 + 滑点敏感性 + 全收益基准。"""
import json

import numpy as np
import pandas as pd

import backtest_strategy as bs
import backtest_v3 as v3
import validate_v3 as val

DATA = bs.DATA
OUT = bs.OUT
MIN_CS = 30


def composite_with(panel, neutral_fn):
    scores = pd.Series(np.nan, index=panel.index)
    orig = val.neutral_rank
    val.neutral_rank = neutral_fn
    try:
        for t, cs in panel.groupby("date"):
            d = cs.dropna(subset=list(val.WEIGHTS))
            if len(d) >= MIN_CS:
                scores.loc[d.index] = val.composite(d)
    finally:
        val.neutral_rank = orig
    return scores


def ic_nonoverlap(panel, score_col):
    ics = []
    q = panel[panel["date"].dt.month.isin([3, 6, 9, 12])]
    for t, cs in q.groupby("date"):
        d = cs[[score_col, "fwd_ret_3m"]].dropna()
        if len(d) < MIN_CS:
            continue
        ics.append(d[score_col].rank().corr(d["fwd_ret_3m"].rank()))
    s = pd.Series(ics)
    return {"ic": float(s.mean()), "ir": float(s.mean() / s.std()),
            "t": float(s.mean() / s.std() * np.sqrt(len(s))), "n": len(s)}


def main():
    panel = pd.read_parquet(DATA / "panel.parquet")
    panel = panel[panel["fwd_ret_3m"].notna()]
    results = {}

    # B2: 收缩 vs 原始中性化
    panel["s_plain"] = composite_with(panel, val.neutral_rank_plain)
    panel["s_shrink"] = composite_with(panel, lambda cs, col: val.neutral_rank(cs, col, shrink_k=5))
    results["neutral_plain"] = ic_nonoverlap(panel, "s_plain")
    results["neutral_shrink_k5"] = ic_nonoverlap(panel, "s_shrink")
    print("[B2] 原始中性化:", results["neutral_plain"], flush=True)
    print("[B2] 收缩(k=5):", results["neutral_shrink_k5"], flush=True)

    # B3: 滑点敏感性（v3plain / v2 / 等权 同口径重跑，统一 2019-07-01 起算）
    bars = v3.load_tax_bars()
    raw = bs.load_raw_close()
    cal = bs.trading_calendar(bars)
    sched_v3 = v3.build_schedule_v3(panel, v3.REVISED_TTM, cal, raw, fin_mode="renorm",
                                    start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"))
    sched_v2 = bs.build_schedule(panel, bs.REVISED, cal, raw,
                                 start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"))
    ew_sched = bs.build_schedule(panel, bs.REVISED, cal, raw,
                                 start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"),
                                 equal_weight=True)
    for slip in [0.001, 0.002, 0.003]:
        bs.COSTS["slippage"] = {"type": "percent", "value": slip}
        p3 = bs.perf(bs.run_bt(bars, sched_v3, "2019-01-01", "2026-12-18"), "2019-07-01", "2026-12-18")
        p2 = bs.perf(bs.run_bt(bars, sched_v2, "2019-01-01", "2026-12-18"), "2019-07-01", "2026-12-18")
        pe = bs.perf(bs.run_bt(bars, ew_sched, "2019-01-01", "2026-12-18", cash=100_000_000), "2019-07-01", "2026-12-18")
        results[f"slip_{slip}"] = {
            "v3_annual": p3["annual_return"], "v2_annual": p2["annual_return"], "ew_annual": pe["annual_return"],
            "v3_excess_pp": (p3["annual_return"] - pe["annual_return"]) * 100,
            "v2_excess_pp": (p2["annual_return"] - pe["annual_return"]) * 100,
        }
        r = results[f"slip_{slip}"]
        print(f"[B3] 滑点{slip*100:.1f}%: v3 {r['v3_annual']*100:.1f}% v2 {r['v2_annual']*100:.1f}% "
              f"等权 {r['ew_annual']*100:.1f}% | 超额 v3 {r['v3_excess_pp']:+.1f}pp v2 {r['v2_excess_pp']:+.1f}pp", flush=True)
    bs.COSTS["slippage"] = {"type": "percent", "value": 0.001}

    # B1: 全收益基准
    idx = pd.read_parquet(DATA / "index_H00300.parquet")
    idx["日期"] = pd.to_datetime(idx["日期"])
    idx = idx.set_index("日期").sort_index()
    for label, start, end in [("full", "2019-07-01", "2026-12-18")] + [
        (str(y), f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31") for y in [2023, 2024, 2025, 2026]
    ]:
        s = idx["收盘"][(idx.index >= start) & (idx.index <= end)]
        total = s.iloc[-1] / s.iloc[0] - 1
        years = len(s) / 252
        results[f"h00300_{label}"] = {"total": float(total), "annual": float((1 + total) ** (1 / years) - 1)}
        print(f"[B1] 300全收益 {label}: 总 {total*100:+.1f}% 年化 {results[f'h00300_{label}']['annual']*100:+.1f}%", flush=True)

    (OUT / "batch_b_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()