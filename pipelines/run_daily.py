"""通用日常编排：对 config/portfolios.yaml 全部组合执行 筛选→调仓(窗口内)→净值→监测。

用法：python pipelines/run_daily.py [--portfolio ID]
"""
import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D, portfolio as P, monitor as M  # noqa: E402
from core.schema import load_costs, load_portfolios, load_rule  # noqa: E402
from pipelines.screen import screen  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--portfolio", default=None)
    args = ap.parse_args()
    P.migrate_legacy()
    pdefs = load_portfolios()
    if args.portfolio:
        pdefs = [p for p in pdefs if p.id == args.portfolio]
    spot, _ = D.get_spot()
    price_map = dict(zip(spot["代码"].astype(str), pd.to_numeric(spot["最新价"], errors="coerce")))
    cache = {}
    for pdef in pdefs:
        print(f"\n==== {pdef.id} ({pdef.pool} × {pdef.rule}) ====")
        key = (pdef.pool, pdef.rule, pdef.base_rule, pdef.top_n)
        if key not in cache:
            cache[key] = screen(pdef.pool, pdef.rule, pdef.base_rule or None,
                                top_n=pdef.top_n or None)
        out = cache[key]
        state = P.load_state(pdef.id) or P.init_state(pdef)
        months = set(range(1, 13)) if pdef.rebalance == "monthly" else None
        ok, msg = P.rebalance_status(state, date.today(), months=months)
        print(f"[窗口] {msg}")
        if ok:
            cost = load_costs(load_rule(pdef.rule).costs)
            P.do_rebalance(pdef.id, state, out["targets"], price_map, cost, date.today())
        nav = P.mark_to_market(pdef.id, state, price_map, date.today())
        print(f"[净值] {nav:,.0f}")
        M.run(pdef)


if __name__ == "__main__":
    main()