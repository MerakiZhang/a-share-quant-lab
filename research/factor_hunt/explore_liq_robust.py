"""候选：lm 非流动性双因子（amihud_20d 高 + amount_20d 低，等权）TopN 的稳健性检验（探索性）。"""
import sys
from pathlib import Path
import pandas as pd, numpy as np
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for p in [str(ROOT), str(HERE)]:
    if p not in sys.path: sys.path.insert(0, p)
from core import data as D, pipeline as PL
from core.schema import RuleDef, load_costs
from g2_oos import bench_stats

W = {'amihud_20d': 0.5, 'amount_20d': 0.5}

def run(pf, bars, raw, cal, topn, slip):
    cost = load_costs('standard'); cost.slippage = slip
    rule = RuleDef(id='x', factors=W, lower_better=['amount_20d'], financials='none',
                   neutralize={'industry': 'plain', 'size_quintile': False}, rebalance='quarterly', top_n=topn)
    exc, anns, dds = [], [], []
    for y in [2023, 2024, 2025, 2026]:
        start, end = f'{y}-01-01', (f'{y}-12-18' if y == 2026 else f'{y}-12-31')
        sched = PL.build_schedule(pf, rule, cal, raw, start=pd.Timestamp(f'{y-1}-12-01'), end=pd.Timestamp(f'{y}-10-31'))
        sched = {d: x for d, x in sched.items() if start <= d <= end}
        res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000); p = PL.perf(res, start, end)
        bw = bench_stats('lm300500', start, end)
        exc.append((p['annual_return'] - bw['annual_return']) * 100); anns.append(p['annual_return'] * 100); dds.append(p['max_drawdown'] * 100)
    return float(np.mean(exc)), anns, dds

def main():
    pf = pd.read_parquet(HERE / 'lm300500_factors.parquet'); pf = pf[pf['pass_base']].copy()
    codes = sorted(pf['code'].unique()); bars = D.load_bars(codes, 'hfq_tax'); raw = PL.load_raw_close(codes); cal = D.trading_calendar(bars)
    for topn, slip in [(10, 0.001), (25, 0.001), (50, 0.001), (25, 0.002), (25, 0.003)]:
        m, anns, dds = run(pf, bars, raw, cal, topn, slip)
        print('top%-2d slip%.1f%% 年均超额 %+5.1fpp | 年收益 %s | 回撤 %s' % (
            topn, slip * 100, m, [round(x, 1) for x in anns], [round(x, 1) for x in dds]), flush=True)

if __name__ == '__main__':
    main()
