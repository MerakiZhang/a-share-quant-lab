"""sc Top3 双护栏验证（PREREG 第8节协议）：价格>=3 + EPS_TTM>=0.05。

对照无护栏版（top5_results.json），采纳门槛：WF均值超额 >= 无护栏-2pp 且回撤不恶化。
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
for p in [ROOT, ROOT / "research", ROOT / "research" / "sc_liq"]:
    sys.path.insert(0, str(p))

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.schema import load_costs  # noqa: E402
import sc_backtest as scb  # noqa: E402
from ew_benchmark import analytical_ew, perf_nav  # noqa: E402

OUT = ROOT / "research" / "sc_liq" / "guard_results.json"
YEARS = [2023, 2024, 2025, 2026]


def main():
    panel = pd.read_parquet(D.panel_path("sc_liq"))
    assert "eps_ttm" in panel.columns, "面板缺eps_ttm，先重建"
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("smallcap")
    cost.slippage = 0.003

    periods = [("full", "2019-07-01", "2026-12-18", pd.Timestamp("2019-01-01"), pd.Timestamp("2026-10-31"))]
    for y in YEARS:
        end = f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        periods.append((f"wf_{y}", f"{y}-01-01", end, pd.Timestamp(f"{y-1}-12-01"), pd.Timestamp(f"{y}-10-31")))

    results = {}
    for guard in [False, True]:
        tag = "guard" if guard else "base"
        for name, start, end, sig_start, sig_end in periods:
            if name == "full":
                weights, _ = scb.train_weights(panel, pd.Timestamp("2023-01-01"))
            else:
                y = int(name.split("_")[1])
                weights, _ = scb.train_weights(panel, pd.Timestamp(f"{y}-01-01"))
            if not weights:
                weights = scb.HYP
            sched = scb.build_schedule(panel, weights, cal, raw, sig_start, sig_end, top_n=3, guard=guard)
            sched = {d: w for d, w in sched.items() if start <= d <= end}
            res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
            p = PL.perf(res, start, end)
            ew = perf_nav(analytical_ew(bars, list(sched.keys()), cost, start, end))
            results[f"{tag}_{name}"] = {**p, "ew_annual": ew["annual_return"],
                                        "excess_pp": (p["annual_return"] - ew["annual_return"]) * 100}
            print(f"[{tag} {name}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}% 超额{results[f'{tag}_{name}']['excess_pp']:+.1f}pp", flush=True)
            OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    g_exc = [results[f"guard_wf_{y}"]["excess_pp"] for y in YEARS]
    b_exc = [results[f"base_wf_{y}"]["excess_pp"] for y in YEARS]
    g_dd = min(results[f"guard_wf_{y}"]["max_drawdown"] for y in YEARS)
    b_dd = min(results[f"base_wf_{y}"]["max_drawdown"] for y in YEARS)
    mean_g, mean_b = sum(g_exc) / 4, sum(b_exc) / 4
    adopted = mean_g >= mean_b - 2 and g_dd >= b_dd - 0.02
    print(f"[裁决] 护栏WF均值 {mean_g:+.1f}pp vs 无护栏 {mean_b:+.1f}pp | 最差回撤 {g_dd*100:.1f}% vs {b_dd*100:.1f}%", flush=True)
    print(f"[裁决] {'adopted' if adopted else 'rejected'}（门槛：均值>=无护栏-2pp 且回撤不恶化）", flush=True)
    results["verdict"] = {"mean_guard": mean_g, "mean_base": mean_b, "adopted": adopted}
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()