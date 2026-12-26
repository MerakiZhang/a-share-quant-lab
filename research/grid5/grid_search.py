"""5只组合 × 调仓频率 × 因子方案 网格分析（探索性，2023–2026 WF）。

目的（用户 2026-12-26 指令）：除了换因子，也检验"调仓频率"与"持仓数量"；
两池各选 5 只候选，做多组对照分析。

配置维度：
- 池：lm300500（costs=standard）、sc_liq（costs=smallcap 0.3%滑点+10%参与率）
- 因子方案：
    lm: lm_liq_v1（候选：非流动性+低成交额）、lm_value_v3（已失效旧规则，作对照）、
        hunt_ir（30因子库按训练期 IC/IR 每年重选、权重∝对齐IR）
    sc: sc_lowturn_v1（现役规则）、hunt_ir（同上）
- 持仓数：lm [5,10,25]、sc [5,10,30]
- 频率：季度（3/6/9/12月信号，次月首个交易日执行）、月度
样本外：逐年 WF（2023–2026），权重/因子筛选只用当年之前数据
基准：池内等权（按相同频率再平衡、零成本解析法；hfq_tax 口径）
结果：research/grid5/results.json
"""
import dataclasses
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
from core.schema import RuleDef, load_costs, load_rule  # noqa: E402
from research.factor_hunt.g1_discover import HYP  # noqa: E402
from research.factor_hunt.g2_oos import select  # noqa: E402

YEARS = [2023, 2024, 2025, 2026]
TOPN = {"lm300500": [5, 10, 25], "sc_liq": [5, 10, 30]}
FREQ_LABEL = {"quarterly": "季度", "monthly": "月度"}
REBAL_MONTHS = {"quarterly": (1, 4, 7, 10), "monthly": tuple(range(1, 13))}


def bench_stats_freq(pool, start, end, freq):
    """池等权基准（零成本解析法），按 freq 再平衡。"""
    codes = sorted(pd.read_parquet(D.panel_path(pool))["code"].unique())
    closes = {}
    for c in codes:
        p = D.market_path(c, "hfq_tax")
        if p.exists():
            closes[c] = pd.read_parquet(p).set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[(px.index >= pd.Timestamp(start)) & (px.index <= pd.Timestamp(end))]
    ret = px.pct_change().fillna(0.0)
    months = px.index.to_period("M")
    rebal_m = set(REBAL_MONTHS[freq])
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
        if i + 1 < len(px) and months[i + 1] != months[i] and months[i + 1].month in rebal_m:
            valid = px.loc[dt].notna()
            w = pd.Series(0.0, index=px.columns)
            w[valid] = 1.0 / max(int(valid.sum()), 1)
    s = pd.Series(nav, index=px.index)
    total = float(s.iloc[-1] / s.iloc[0] - 1)
    years = (len(s) - 1) / 252
    annual = float((1 + total) ** (1 / years) - 1) if years > 0 else float("nan")
    return {"total_return": total, "annual_return": annual,
            "max_drawdown": float((s / s.cummax() - 1).min())}


def run_year(pool, pf, bars, raw_close, cal, cost, rule, y, start, end):
    sched = PL.build_schedule(pf, rule, cal, raw_close,
                              start=pd.Timestamp(f"{y-1}-12-01"),
                              end=pd.Timestamp(f"{y}-11-30" if rule.rebalance == "monthly" else f"{y}-10-31"))
    sched = {d: w for d, w in sched.items() if start <= d <= end}
    if not sched:
        return {"annual_return": float("nan"), "total_return": float("nan"),
                "max_drawdown": float("nan"), "no_sched": True}
    res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
    return PL.perf(res, start, end)


def main():
    out = {}
    for pool in ["lm300500", "sc_liq"]:
        print(f"\n########## {pool} ##########", flush=True)
        pf = pd.read_parquet(HERE.parent / "factor_hunt" / f"{pool}_factors.parquet")
        pf = pf[pf["pass_base"]].copy()
        codes = sorted(pf["code"].unique())
        bars = D.load_bars(codes, "hfq_tax")
        raw_close = PL.load_raw_close(codes)
        cal = D.trading_calendar(bars)

        # 基准（两种频率各算一次/年）
        benches = {}
        for freq in ["quarterly", "monthly"]:
            for y in YEARS:
                start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
                benches[(freq, y)] = bench_stats_freq(pool, start, end, freq)

        # ---- 方案1：固定权重规则（来自 config/rules） ----
        rule_ids = ["lm_liq_v1", "lm_value_v3"] if pool == "lm300500" else ["sc_lowturn_v1"]
        fixed_rules = {r: load_rule(r) for r in rule_ids}
        # 缓存全区间 schedule，避免重复打分
        for rname, base_rule in fixed_rules.items():
            cost = load_costs(base_rule.costs)
            for freq in ["quarterly", "monthly"]:
                for n in TOPN[pool]:
                    rule = dataclasses.replace(base_rule, top_n=n, rebalance=freq)
                    sched_full = PL.build_schedule(pf, rule, cal, raw_close,
                                                   start=pd.Timestamp("2022-11-01"),
                                                   end=pd.Timestamp("2026-11-30"))
                    key = f"{pool}|{rname}|{freq}|top{n}"
                    rows = {}
                    for y in YEARS:
                        start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
                        sched = {d: w for d, w in sched_full.items() if start <= d <= end}
                        if not sched:
                            p = {"annual_return": float("nan"), "total_return": float("nan"),
                                 "max_drawdown": float("nan"), "no_sched": True}
                        else:
                            res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
                            p = PL.perf(res, start, end)
                        b = benches[(freq, y)]
                        rows[y] = {**p, "excess_pp": (p["annual_return"] - b["annual_return"]) * 100}
                    out[key] = rows
                    exc = [rows[y]["excess_pp"] for y in YEARS]
                    anns = [rows[y]["annual_return"] * 100 for y in YEARS]
                    dds = [rows[y]["max_drawdown"] * 100 for y in YEARS]
                    print(f"[{pool}] {rname:<14s} {FREQ_LABEL[freq]} top{n:<2d} | 年均超额 {np.mean(exc):+6.1f}pp "
                          f"| 年收益 {[round(x, 1) for x in anns]} | 最差回撤 {min(dds):.1f}% "
                          f"| 跑赢 {sum(1 for x in exc if x > 0)}/4", flush=True)

        # ---- 方案2：因子库 hunt_ir（每年重选，权重∝对齐IR） ----
        cost = load_costs("standard" if pool == "lm300500" else "smallcap")
        for freq in ["quarterly", "monthly"]:
            for n in TOPN[pool]:
                key = f"{pool}|hunt_ir|{freq}|top{n}"
                rows = {}
                for y in YEARS:
                    train = pf[pf["date"] < pd.Timestamp(f"{y}-01-01")]
                    w = select(train)
                    if not w:
                        rows[y] = {"annual_return": float("nan"), "total_return": float("nan"),
                                   "max_drawdown": float("nan"), "no_rule": True, "excess_pp": float("nan")}
                        continue
                    rule = RuleDef(id="hunt", factors=w, lower_better=[f for f in w if HYP[f]],
                                   financials="none", neutralize={"industry": "plain", "size_quintile": False},
                                   rebalance=freq, top_n=n)
                    start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
                    p = run_year(pool, pf, bars, raw_close, cal, cost, rule, y, start, end)
                    b = benches[(freq, y)]
                    rows[y] = {**p, "excess_pp": (p["annual_return"] - b["annual_return"]) * 100,
                               "n_factors": len(w)}
                    print(f"    [hunt {pool} {y}] 选{len(w)}因子 {list(w)}", flush=True)
                out[key] = rows
                exc = [rows[y]["excess_pp"] for y in YEARS]
                anns = [rows[y]["annual_return"] * 100 for y in YEARS]
                print(f"[{pool}] hunt_ir        {FREQ_LABEL[freq]} top{n:<2d} | 年均超额 {np.nanmean(exc):+6.1f}pp "
                      f"| 年收益 {[round(x, 1) for x in anns]} | 跑赢 {sum(1 for x in exc if x > 0)}/4", flush=True)
        out[f"__benches_{pool}"] = {f"{freq}_{y}": benches[(freq, y)] for freq in ["quarterly", "monthly"] for y in YEARS}
        (HERE / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print("\n保存: research/grid5/results.json", flush=True)


if __name__ == "__main__":
    main()
