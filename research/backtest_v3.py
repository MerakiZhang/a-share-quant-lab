"""批次A4：v3 回测（TTM因子 + 红利税行情 + 金融股区分 + 不重叠训练选权）。

对照 v2 数字，输出 backtest_v3_results.json 与净值曲线。
变体：fin=renorm（金融股仅PB/PE打分）为主；fin=exclude（整体剔除金融）做全区间对照。
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import backtest_strategy as bs
from validate_v3 import composite, neutral_rank, FIN_PATTERN

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.domain.filters import apply_panel_filters  # noqa: E402
from core.schema import load_rule  # noqa: E402

RULE_V3 = load_rule("lm_value_v3")  # 筛选口径与生产一致（pe<=60/pb<=10/流动性/市值/require_cols）

DATA = bs.DATA
OUT = bs.OUT
REVISED_TTM = {"cash_quality_ttm": (0.40, False), "pb": (0.35, True), "pe_ttm": (0.25, True)}
FACTORS_TTM = {"cash_quality_ttm": False, "pb": True, "pe_ttm": True}
TOP_N = 25


def load_tax_bars():
    bars = {}
    for p in sorted((DATA / "hist_hfq_tax").glob("*.parquet")):
        df = pd.read_parquet(p)
        if len(df) < 100:
            continue
        bars[p.stem] = df[["date", "open", "high", "low", "close", "volume"]]
    return bars


def build_schedule_v3(panel, weights, calendar, raw_close, fin_mode="renorm",
                      start=None, end=None, top_n=TOP_N):
    schedule = {}
    for t, cs in panel.groupby("date"):
        if t.month not in bs.QUARTER_MONTHS:
            continue
        if start is not None and t < start:
            continue
        if end is not None and t > end:
            continue
        after = calendar[calendar > t]
        if len(after) == 0:
            continue
        exec_date = after[0]
        cs = apply_panel_filters(cs, RULE_V3)  # 2026-12-26 修正：研究回测此前未应用生产筛选条件
        d = cs.dropna(subset=list(weights))
        if fin_mode == "exclude":
            d = d[~d["industry"].fillna("").str.contains(FIN_PATTERN)]
        if len(d) < top_n:
            continue
        d = d.assign(score=composite(d, weights))
        d = d.dropna(subset=["score"]).sort_values("score", ascending=False)
        targets = {}
        for row in d.itertuples(index=False):
            if len(targets) >= top_n:
                break
            if bs.limit_up_closed(row.code, exec_date, raw_close):
                continue
            targets[row.code] = 1.0 / top_n
        schedule[exec_date.strftime("%Y-%m-%d")] = targets
    return schedule


def train_weights_v3(panel, train_end):
    """不重叠季末采样选权（规则与v2一致：|IC|>=0.02 且对齐IR>=0.3，权重∝IR）。"""
    train = panel[(panel["date"] < train_end) & panel["date"].dt.month.isin([3, 6, 9, 12])]
    stats = {}
    for f, lb in FACTORS_TTM.items():
        ics = []
        for t, cs in train.groupby("date"):
            d = cs[[f, "fwd_ret_3m", "industry"]].dropna(subset=[f, "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x = neutral_rank(d, f)
            ic = x.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic):
                ics.append(ic)
        if len(ics) < 6:
            continue
        s = pd.Series(ics)
        aligned = s * (-1 if lb else 1)
        ir = float(aligned.mean() / aligned.std()) if aligned.std() > 0 else 0.0
        stats[f] = {"ic": float(s.mean()), "aligned_ir": ir}
    picked = {f: v for f, v in stats.items() if v["aligned_ir"] >= 0.3 and abs(v["ic"]) >= 0.02}
    if not picked:
        return None, stats
    tot = sum(v["aligned_ir"] for v in picked.values())
    return {f: (v["aligned_ir"] / tot, FACTORS_TTM[f]) for f, v in picked.items()}, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fin", choices=["renorm", "exclude"], default="renorm")
    ap.add_argument("--wf", action="store_true")
    args = ap.parse_args()

    # 统一用仓库数据（data/market 与 data/panels），2026-12-26起不再读 research/data 旧副本
    panel = pd.read_parquet(D.panel_path("lm300500"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw_close = PL.load_raw_close(codes)
    calendar = D.trading_calendar(bars)
    print(f"[v3数据] 税务行情 {len(bars)} 只（仓库 data/market）", flush=True)

    results = {}
    tag = args.fin
    sched = build_schedule_v3(panel, REVISED_TTM, calendar, raw_close, fin_mode=args.fin,
                              start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"))
    res = bs.run_bt(bars, sched, "2019-01-01", "2026-12-18")
    results[f"full_v3_{tag}"] = bs.perf(res, "2019-07-01", "2026-12-18")
    eq = res.equity_curve_daily
    if isinstance(eq, pd.Series):
        eq.to_csv(OUT / f"equity_full_v3_{tag}.csv", encoding="utf-8-sig")
    print(f"[v3全区间 fin={tag}] {results[f'full_v3_{tag}']}", flush=True)
    eqp = pd.read_csv(OUT / f"equity_full_v3_{tag}.csv", index_col=0, parse_dates=True).iloc[:, 0]
    eqp.index = eqp.index.tz_localize(None)
    annual = eqp.resample("YE").last().pct_change()
    annual.iloc[0] = eqp.resample("YE").last().iloc[0] / 1_000_000 - 1
    print("[v3全区间] 分年度:", {d.year: f"{v*100:+.1f}%" for d, v in annual.items()}, flush=True)

    if args.wf:
        for year in [2023, 2024, 2025, 2026]:
            weights, stats = train_weights_v3(panel, pd.Timestamp(f"{year}-01-01"))
            wdesc = {f: round(w, 3) for f, (w, _) in weights.items()} if weights else "无达标->等权"
            print(f"[v3 WF {year}] 选权: {wdesc}", flush=True)
            sig_start = pd.Timestamp(f"{year-1}-12-01")
            sig_end = pd.Timestamp(f"{year}-10-31")
            if weights:
                s = build_schedule_v3(panel, weights, calendar, raw_close, fin_mode=args.fin,
                                      start=sig_start, end=sig_end)
            else:
                s = bs.build_schedule(panel, bs.REVISED, calendar, raw_close,
                                      start=sig_start, end=sig_end, equal_weight=True)
            s = {d: w for d, w in s.items() if d.startswith(str(year))}
            end = f"{year}-12-18" if year == 2026 else f"{year}-12-31"
            r = bs.run_bt(bars, s, f"{year}-01-01", end)
            results[f"wf_v3_{year}_{tag}"] = bs.perf(r, f"{year}-01-01", end)
            results[f"wf_v3_{year}_{tag}"]["weights"] = wdesc
            print(f"[v3 WF {year}] {results[f'wf_v3_{year}_{tag}']}", flush=True)

    (OUT / f"backtest_v3_results_{tag}.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()