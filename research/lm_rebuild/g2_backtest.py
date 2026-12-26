"""lm 重研 G2/G2b：WF 2023–2026 回测（规则层 Top25 + 组合层 Top2 季度/月度）。

协议（PREREG.md）：
- 训练：PL.train_weights（季末不重叠 IC/IR 门槛 0.02/0.3，权重∝对齐IR），只用测试年之前数据
- 回测：PL.run_backtest，standard 成本，hfq_tax，季度调仓，涨停剔除（core.pipeline.build_schedule）
- 基准：池等权（季度再平衡、hfq_tax 含分红、零成本解析法），全 800 只成分
- 输出 research/lm_rebuild/g2_results.json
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
from core.schema import RuleDef, load_costs  # noqa: E402
from core.monitor import ew_nav  # noqa: E402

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
YEARS = [2023, 2024, 2025, 2026]
OUT = HERE / "g2_results.json"


def bench_stats(pool_id, start, end):
    """池等权：季度再平衡、hfq 含分红（monitor.ew_nav 同口径但按成本=0 的含税行情？）——
    这里用 hfq_tax 日收益、季度再平衡、零成本：从 hfq_tax 收盘价构造。"""
    codes = sorted(pd.read_parquet(D.panel_path(pool_id))["code"].unique())
    closes = {}
    for c in codes:
        p = D.market_path(c, "hfq_tax")
        if p.exists():
            df = pd.read_parquet(p)
            closes[c] = df.set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[(px.index >= pd.Timestamp(start)) & (px.index <= pd.Timestamp(end))]
    if len(px) < 2:
        return {}
    ret = px.pct_change().fillna(0.0)
    months = px.index.to_period("M")
    w = pd.Series(0.0, index=px.columns)
    v0 = px.iloc[0].notna()
    w[v0] = 1.0 / max(int(v0.sum()), 1)
    nav = []
    val = 1.0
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
    n = len(s) - 1
    years = n / 252
    annual = float((1 + total) ** (1 / years) - 1) if years > 0 else float("nan")
    mdd = float((s / s.cummax() - 1).min())
    return {"total_return": total, "annual_return": annual, "max_drawdown": mdd}


def make_rule(weights, top_n, rebalance="quarterly"):
    return RuleDef(id="lm_rebuild", factors=weights,
                   lower_better=[f for f in weights if HYP[f]],
                   financials="renorm" if "cash_quality_ttm" in weights else "none",
                   neutralize={"industry": "plain", "size_quintile": False},
                   rebalance=rebalance, top_n=top_n)


def run_one(tag, pf, bars, raw_close, cal, cost, weights, top_n, rebalance, y):
    start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
    if not weights:
        return {"annual_return": 0.0, "total_return": 0.0, "max_drawdown": 0.0, "n_days": 0, "no_rule": True}
    rule = make_rule(weights, top_n, rebalance)
    sig_end = pd.Timestamp(f"{y}-11-30") if rebalance == "monthly" else pd.Timestamp(f"{y}-10-31")
    sched = PL.build_schedule(pf, rule, cal, raw_close,
                              start=pd.Timestamp(f"{y-1}-12-01"), end=sig_end)
    sched = {d: w for d, w in sched.items() if start <= d <= end}
    res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
    p = PL.perf(res, start, end)
    p["no_rule"] = False
    return p


def main():
    panel = pd.read_parquet(HERE / "panel.parquet")
    pf = panel[panel["pass_base"]].copy()
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw_close = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("standard")
    print(f"[G2] 面板 {len(panel)} 行，pass_base {len(pf)} 行，行情 {len(bars)} 只", flush=True)

    results = {}
    for y in YEARS:
        start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        bw = bench_stats("lm300500", start, end)
        weights, _ = PL.train_weights(pf, HYP, pd.Timestamp(f"{y}-01-01"))
        wdesc = {k: round(v, 3) for k, v in weights.items()} if weights else None
        print(f"\n[{y}] 训练选权: {wdesc} | 等权基准 年化 {bw.get('annual_return', 0)*100:+.1f}% "
              f"回撤 {bw.get('max_drawdown', 0)*100:.1f}%", flush=True)
        results[f"bench_{y}"] = bw
        for name, top_n, reb in [("top25_q", 25, "quarterly"), ("top2_q", 2, "quarterly"), ("top2_m", 2, "monthly")]:
            p = run_one(name, pf, bars, raw_close, cal, cost, weights, top_n, reb, y)
            ex = (p["annual_return"] - bw.get("annual_return", 0)) * 100
            results[f"{name}_{y}"] = {**p, "excess_pp": ex, "weights": wdesc}
            print(f"  {name:8s} 年化 {p['annual_return']*100:+6.1f}% 回撤 {p['max_drawdown']*100:6.1f}% "
                  f"超额 {ex:+6.1f}pp", flush=True)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print("\n===== 汇总 =====", flush=True)
    summary = {}
    for name in ["top25_q", "top2_q", "top2_m"]:
        exc = [results[f"{name}_{y}"]["excess_pp"] for y in YEARS]
        ann = [results[f"{name}_{y}"]["annual_return"] for y in YEARS]
        dds = [results[f"{name}_{y}"]["max_drawdown"] for y in YEARS]
        summary[name] = {"mean_annual": float(np.mean(ann)), "mean_excess_pp": float(np.mean(exc)),
                         "worst_dd": float(min(dds))}
        print(f"{name:8s} WF均值年化 {np.mean(ann)*100:+.1f}% | 均值超额 {np.mean(exc):+.1f}pp | 最差年回撤 {min(dds)*100:.1f}%", flush=True)
    g2 = summary["top25_q"]["mean_excess_pp"] > 3.0
    print(f"\n[G2裁决] Top25 季度均值超额 {summary['top25_q']['mean_excess_pp']:+.1f}pp -> {'PASS' if g2 else 'FAIL'}", flush=True)
    (HERE / "g2_summary.json").write_text(json.dumps({"summary": summary, "G2_pass": bool(g2)},
                                                     ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
