"""因子库 WF 样本外验证（2023–2026，两个池）。

协议（PREREG.md）：
- 每年用该年之前全部数据重选因子：季末不重叠 3 月 IC 门槛(|IC|≥0.02、对齐IR≥0.3、正率≥0.55)，
  权重∝对齐IR；行业 plain 中性化；季末调仓；standard 成本；涨停剔除；hfq_tax 红利税
- 基准：池等权（季度再平衡、hfq_tax、零成本解析法）
- 每年输出：规则层 TopN 与集中层小 TopN 的收益/超额/回撤
输出 research/factor_hunt/oos_{pool}.json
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

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.factors import neutral_rank  # noqa: E402
from core.schema import RuleDef, load_costs  # noqa: E402
from research.factor_hunt.g1_discover import HYP  # noqa: E402

YEARS = [2023, 2024, 2025, 2026]
Q = [3, 6, 9, 12]
TARGETS = {"lm300500": [25, 10, 2], "sc_liq": [30, 10, 3]}


def bench_stats(pool, start, end):
    codes = sorted(pd.read_parquet(D.panel_path(pool))["code"].unique())
    closes = {}
    for c in codes:
        p = D.market_path(c, "hfq_tax")
        if p.exists():
            df = pd.read_parquet(p)
            closes[c] = df.set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[(px.index >= pd.Timestamp(start)) & (px.index <= pd.Timestamp(end))]
    ret = px.pct_change().fillna(0.0)
    months = px.index.to_period("M")
    w = pd.Series(0.0, index=px.columns)
    v0 = px.iloc[0].notna()
    w[v0] = 1.0 / max(int(v0.sum()), 1)
    nav, val = [], 1.0
    for i, dt in enumerate(px.index):
        r = ret.loc[dt]
        g = float((w * (1 + r)).sum())
        if g <= 0:
            g = 1.0
        val *= g
        w = w * (1 + r) / g
        nav.append(val)
        if i + 1 < len(px) and months[i + 1] != months[i] and months[i + 1].month in (1, 4, 7, 10):
            valid = px.loc[dt].notna()
            w = pd.Series(0.0, index=px.columns)
            w[valid] = 1.0 / max(int(valid.sum()), 1)
    s = pd.Series(nav, index=px.index)
    total = float(s.iloc[-1] / s.iloc[0] - 1)
    years = (len(s) - 1) / 252
    annual = float((1 + total) ** (1 / years) - 1) if years > 0 else float("nan")
    return {"total_return": total, "annual_return": annual,
            "max_drawdown": float((s / s.cummax() - 1).min())}


def factor_ic_window(train, f, lb):
    ics = []
    q = train[train["date"].dt.month.isin(Q)]
    for t, cs in q.groupby("date"):
        d = cs[[f, "fwd_ret_3m", "industry"]].dropna(subset=[f, "fwd_ret_3m"])
        if len(d) < 30:
            continue
        x = neutral_rank(d, f, "plain")
        ic = x.corr(d["fwd_ret_3m"].rank())
        if not pd.isna(ic):
            ics.append(ic)
    if len(ics) < 6:
        return None
    s = pd.Series(ics)
    aligned = s * (-1 if lb else 1)
    std = aligned.std()
    ir = float(aligned.mean() / std) if std > 0 else 0.0
    return {"n": len(ics), "ic_mean": float(s.mean()), "aligned_ir": ir,
            "pos_rate": float((aligned > 0).mean())}


def select(train):
    stats, picked = {}, {}
    for f, lb in HYP.items():
        st = factor_ic_window(train, f, lb)
        if st is None:
            continue
        stats[f] = st
        if abs(st["ic_mean"]) >= 0.02 and st["aligned_ir"] >= 0.3 and st["pos_rate"] >= 0.55:
            picked[f] = st["aligned_ir"]
    if not picked:
        return None
    tot = sum(picked.values())
    return {f: round(w / tot, 4) for f, w in picked.items()}


def make_rule(weights, top_n):
    return RuleDef(id="hunt", factors=weights, lower_better=[f for f in weights if HYP[f]],
                   financials="none", neutralize={"industry": "plain", "size_quintile": False},
                   rebalance="quarterly", top_n=top_n)


def run_pool(pool):
    pf = pd.read_parquet(HERE / f"{pool}_factors.parquet")
    pf = pf[pf["pass_base"]].copy()
    codes = sorted(pf["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw_close = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("standard")
    print(f"\n########## {pool} ##########", flush=True)
    results = {}
    for y in YEARS:
        start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        bw = bench_stats(pool, start, end)
        weights = select(pf[pf["date"] < pd.Timestamp(f"{y}-01-01")])
        results[f"bench_{y}"] = bw
        print(f"\n[{pool} {y}] 选权({len(weights) if weights else 0}因子): {weights} | 等权 {bw['annual_return']*100:+.1f}% 回撤 {bw['max_drawdown']*100:.1f}%", flush=True)
        for n in TARGETS[pool]:
            if not weights:
                p = {"annual_return": 0.0, "total_return": 0.0, "max_drawdown": 0.0, "no_rule": True}
            else:
                rule = make_rule(weights, n)
                sched = PL.build_schedule(pf, rule, cal, raw_close,
                                          start=pd.Timestamp(f"{y-1}-12-01"), end=pd.Timestamp(f"{y}-10-31"))
                sched = {d: w for d, w in sched.items() if start <= d <= end}
                res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
                p = PL.perf(res, start, end)
            ex = (p["annual_return"] - bw["annual_return"]) * 100
            results[f"top{n}_{y}"] = {**p, "excess_pp": ex}
            print(f"  top{n:<2d} 年化 {p['annual_return']*100:+6.1f}% 回撤 {p['max_drawdown']*100:6.1f}% 超额 {ex:+6.1f}pp", flush=True)
        (HERE / f"oos_{pool}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"\n===== {pool} 汇总 =====", flush=True)
    summary = {}
    for n in TARGETS[pool]:
        exc = [results[f"top{n}_{y}"]["excess_pp"] for y in YEARS]
        ann = [results[f"top{n}_{y}"]["annual_return"] for y in YEARS]
        win = sum(1 for x in exc if x > 0)
        summary[f"top{n}"] = {"mean_excess_pp": float(np.mean(exc)), "mean_annual": float(np.mean(ann)),
                              "win_years": int(win), "excess": [round(x, 1) for x in exc]}
        print(f"top{n:<2d} 年均超额 {np.mean(exc):+.1f}pp | 年均收益 {np.mean(ann)*100:+.1f}% | 跑赢年数 {win}/4 | 逐年 {summary[f'top{n}']['excess']}", flush=True)
    (HERE / f"oos_summary_{pool}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    for p in ["lm300500", "sc_liq"]:
        run_pool(p)
