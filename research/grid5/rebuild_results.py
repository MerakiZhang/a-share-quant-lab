"""重建 results.json：修复 grid_search.py 首轮键名跨池冲突（hunt_ir 同名覆盖）。

- 旧键：fixed 规则无池前缀；hunt_ir|freq|topN 被两个池共用（后写的 sc 覆盖 lm 的 top5/top10，lm 的 top25 与 sc 的 top30 无冲突）
- 本脚本：① 给所有既有键加池前缀；② 重算 lm300500 的 hunt_ir 6 个配置写入带前缀键。
"""
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for p in [str(ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.schema import RuleDef, load_costs, load_rule  # noqa: E402
from research.factor_hunt.g1_discover import HYP  # noqa: E402
from research.factor_hunt.g2_oos import select  # noqa: E402

YEARS = [2023, 2024, 2025, 2026]
FREQS = ["quarterly", "monthly"]
TOPN = [5, 10, 25]


def main():
    rj = HERE / "results.json"
    old = json.loads(rj.read_text(encoding="utf-8"))
    fixed = {"lm_liq_v1": "lm300500", "lm_value_v3": "lm300500", "sc_lowturn_v1": "sc_liq"}
    new = {k: v for k, v in old.items() if k.startswith("__")}
    for k, v in old.items():
        if k.startswith("__"):
            continue
        parts = k.split("|")
        if parts[0] == "hunt_ir":
            # 旧 json 里 hunt_ir|quarterly|top25 是 lm 写的；top5/top10/top30 是 sc 覆盖的
            pool = "lm300500" if parts[-1] == "top25" else "sc_liq"
            new[f"{pool}|{k}"] = v
        else:
            pool = fixed.get(parts[0], "lm300500")
            new[f"{pool}|{k}"] = v

    # 重算 lm300500 hunt_ir（旧 json 被 sc 覆盖）
    pool = "lm300500"
    pf = pd.read_parquet(HERE.parent / "factor_hunt" / f"{pool}_factors.parquet")
    pf = pf[pf["pass_base"]].copy()
    codes = sorted(pf["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw_close = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("standard")
    benches = new[f"__benches_{pool}"]
    for freq in FREQS:
        for n in TOPN:
            rows = {}
            for y in YEARS:
                train = pf[pf["date"] < pd.Timestamp(f"{y}-01-01")]
                w = select(train)
                if not w:
                    rows[y] = {"annual_return": float("nan"), "excess_pp": float("nan"), "no_rule": True}
                    continue
                rule = RuleDef(id="hunt", factors=w, lower_better=[f for f in w if HYP[f]],
                               financials="none", neutralize={"industry": "plain", "size_quintile": False},
                               rebalance=freq, top_n=n)
                start, end = f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31"
                sched = PL.build_schedule(pf, rule, cal, raw_close,
                                          start=pd.Timestamp(f"{y-1}-12-01"),
                                          end=pd.Timestamp(f"{y}-11-30" if freq == "monthly" else f"{y}-10-31"))
                sched = {d: x for d, x in sched.items() if start <= d <= end}
                res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
                p = PL.perf(res, start, end)
                b = benches[f"{freq}_{y}"]["annual_return"]
                rows[y] = {**p, "excess_pp": (p["annual_return"] - b) * 100, "n_factors": len(w)}
            key = f"{pool}|hunt_ir|{freq}|top{n}"
            new[key] = rows
            exc = [rows[y]["excess_pp"] for y in YEARS]
            print(f"{key} 年均超额 {np.mean(exc):+6.1f}pp | 年收益 {[round(rows[y]['annual_return']*100,1) for y in YEARS]}", flush=True)
    rj.write_text(json.dumps(new, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("results.json rebuilt:", len(new), "keys")


if __name__ == "__main__":
    main()
