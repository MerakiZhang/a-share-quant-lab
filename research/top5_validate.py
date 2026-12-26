"""top5 规格验证：lm_v3 Top2 + sc_v1 Top3（组合级覆盖，2026-12-26 用户决策）。

期间/选权/成本与已验证的 25/30 只规格完全一致，仅持仓数不同——
量化集中度对收益与回撤的影响，上线前必过。输出 research/top5_results.json。
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
for p in [ROOT, ROOT / "research", ROOT / "research" / "sc_liq"]:
    sys.path.insert(0, str(p))

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.schema import load_costs  # noqa: E402
import backtest_strategy as bs  # noqa: E402
import backtest_v3 as v3  # noqa: E402
import sc_backtest as scb  # noqa: E402
from ew_benchmark import analytical_ew, perf_nav  # noqa: E402

OUT = ROOT / "research" / "top5_results.json"
results = {}


def run_lm():
    panel = pd.read_parquet(D.panel_path("lm300500"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw = PL.load_raw_close(codes)
    cal = bs.trading_calendar(bars)
    cost = load_costs("standard")
    print(f"[lm数据] {len(bars)} 只税务行情", flush=True)

    # 全区间参考（与v3原口径同：REVISED_TTM固定权重，样本内明示）
    sched = v3.build_schedule_v3(panel, v3.REVISED_TTM, cal, raw, fin_mode="renorm",
                                 start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"), top_n=2)
    res = bs.run_bt(bars, sched, "2019-01-01", "2026-12-18")
    p = bs.perf(res, "2019-07-01", "2026-12-18")
    ew = perf_nav(analytical_ew(bars, list(sched.keys()), cost, "2019-07-01", "2026-12-18"))
    results["lm_full"] = {**p, "ew_annual": ew["annual_return"],
                          "excess_pp": (p["annual_return"] - ew["annual_return"]) * 100}
    print(f"[lm full] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}% 等权{ew['annual_return']*100:+.1f}%", flush=True)

    for y in [2023, 2024, 2025, 2026]:
        weights, _ = v3.train_weights_v3(panel, pd.Timestamp(f"{y}-01-01"))
        sig_start, sig_end = pd.Timestamp(f"{y-1}-12-01"), pd.Timestamp(f"{y}-10-31")
        if weights:
            s = v3.build_schedule_v3(panel, weights, cal, raw, fin_mode="renorm",
                                     start=sig_start, end=sig_end, top_n=2)
        else:
            s = bs.build_schedule(panel, bs.REVISED, cal, raw, start=sig_start, end=sig_end, equal_weight=True)
        s = {d: w for d, w in s.items() if d.startswith(str(y))}
        end = f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        r = bs.run_bt(bars, s, f"{y}-01-01", end)
        p = bs.perf(r, f"{y}-01-01", end)
        ew = perf_nav(analytical_ew(bars, list(s.keys()), cost, f"{y}-01-01", end))
        results[f"lm_wf_{y}"] = {**p, "ew_annual": ew["annual_return"],
                                 "excess_pp": (p["annual_return"] - ew["annual_return"]) * 100}
        print(f"[lm wf{y}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}% 超额{results[f'lm_wf_{y}']['excess_pp']:+.1f}pp", flush=True)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run_sc():
    panel = pd.read_parquet(D.panel_path("sc_liq"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("smallcap")
    cost.slippage = 0.003
    print(f"[sc数据] {len(bars)} 只税务行情，滑点0.3%", flush=True)

    periods = [("full", "2019-07-01", "2026-12-18", pd.Timestamp("2019-01-01"), pd.Timestamp("2026-10-31"))]
    for y in [2023, 2024, 2025, 2026]:
        end = f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        periods.append((f"wf_{y}", f"{y}-01-01", end, pd.Timestamp(f"{y-1}-12-01"), pd.Timestamp(f"{y}-10-31")))

    for name, start, end, sig_start, sig_end in periods:
        if name.startswith("wf_"):
            y = int(name.split("_")[1])
            weights, _ = scb.train_weights(panel, pd.Timestamp(f"{y}-01-01"))
            if weights:
                sched = scb.build_schedule(panel, weights, cal, raw, sig_start, sig_end, top_n=3, guard=True)
            else:
                sched = scb.build_schedule(panel, scb.HYP, cal, raw, sig_start, sig_end, equal_weight=True)
        else:
            weights, _ = scb.train_weights(panel, pd.Timestamp("2023-01-01"))
            if weights is None:
                raise RuntimeError("全区间训练窗无达标因子")
            sched = scb.build_schedule(panel, weights, cal, raw, sig_start, sig_end, top_n=3, guard=True)
        sched = {d: w for d, w in sched.items() if start <= d <= end}
        res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
        p = PL.perf(res, start, end)
        ew = perf_nav(analytical_ew(bars, list(sched.keys()), cost, start, end))
        od = res.orders_df
        fill = float((od["status"] == "filled").mean()) if od is not None and len(od) else 1.0
        results[f"sc_{name}"] = {**p, "ew_annual": ew["annual_return"],
                                 "excess_pp": (p["annual_return"] - ew["annual_return"]) * 100, "fill_rate": fill}
        print(f"[sc {name}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}% 超额{results[f'sc_{name}']['excess_pp']:+.1f}pp 成交率{fill*100:.0f}%", flush=True)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    run_lm()
    run_sc()
    exc_lm = [results[f"lm_wf_{y}"]["excess_pp"] for y in [2023, 2024, 2025, 2026]]
    exc_sc = [results[f"sc_wf_{y}"]["excess_pp"] for y in [2023, 2024, 2025, 2026]]
    print(f"[汇总] lm Top2 样本外平均超额 {sum(exc_lm)/4:+.1f}pp（25只规格约+2.7pp）", flush=True)
    print(f"[汇总] sc Top3 样本外平均超额 {sum(exc_sc)/4:+.1f}pp（30只规格+22.7pp）", flush=True)