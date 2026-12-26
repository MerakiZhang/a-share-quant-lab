"""5只集中组合的稳健性检验（探索性，2023–2026 WF）。

- 滑点敏感性：lm_liq_v1 top5 季度（standard 0.1% → 0.2/0.3%）
              sc_lowturn_v1 top5 季度（smallcap 0.3% → 0.5%）
- 输出：research/grid5/robust5.json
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
from core.schema import load_costs, load_rule  # noqa: E402

YEARS = [2023, 2024, 2025, 2026]


def bench_annual(pool, freq_year_key):
    r = json.load(open(HERE / "results.json"))
    return r[f"__benches_{pool}"][freq_year_key]["annual_return"]


def main():
    out = {}
    cfgs = [
        ("lm300500", "lm_liq_v1", "quarterly", [0.001, 0.002, 0.003]),
        ("sc_liq", "sc_lowturn_v1", "quarterly", [0.003, 0.005]),
    ]
    for pool, rname, freq, slips in cfgs:
        pf = pd.read_parquet(HERE.parent / "factor_hunt" / f"{pool}_factors.parquet")
        pf = pf[pf["pass_base"]].copy()
        codes = sorted(pf["code"].unique())
        bars = D.load_bars(codes, "hfq_tax")
        raw_close = PL.load_raw_close(codes)
        cal = D.trading_calendar(bars)
        base_rule = load_rule(rname)
        rule = dataclasses.replace(base_rule, top_n=5, rebalance=freq)
        sched_full = PL.build_schedule(pf, rule, cal, raw_close,
                                       start=pd.Timestamp("2022-11-01"), end=pd.Timestamp("2026-11-30"))
        for slip in slips:
            cost = load_costs(base_rule.costs)
            cost.slippage = slip
            rows = {}
            for y in YEARS:
                start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
                sched = {d: w for d, w in sched_full.items() if start <= d <= end}
                res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
                p = PL.perf(res, start, end)
                b = bench_annual(pool, f"quarterly_{y}")
                rows[y] = {**p, "excess_pp": (p["annual_return"] - b) * 100}
            out[f"{pool}|{rname}|top5|slip{slip}"] = rows
            exc = [rows[y]["excess_pp"] for y in YEARS]
            print(f"[{pool}] {rname} top5 滑点{slip*100:.1f}% | 年均超额 {np.mean(exc):+6.1f}pp "
                  f"| 年收益 {[round(rows[y]['annual_return']*100,1) for y in YEARS]} "
                  f"| 跑赢 {sum(1 for x in exc if x>0)}/4", flush=True)
            (HERE / "robust5.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
