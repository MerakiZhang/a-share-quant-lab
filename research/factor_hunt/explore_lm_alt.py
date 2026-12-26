"""探索：lm 池非防御方向（高波动/高换手/动量/52周高）与单因子的 OOS 表现（探索性，非正式预注册）。"""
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

def main():
    pf = pd.read_parquet(HERE / 'lm300500_factors.parquet'); pf = pf[pf['pass_base']].copy()
    codes = sorted(pf['code'].unique()); bars = D.load_bars(codes, 'hfq_tax'); raw = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars); cost = load_costs('standard')
    ideas = {
        'high_vol60': ('vol_60d', False), 'high_TO20': ('turnover_20d', False),
        'high_mom12': ('mom_12_1', False), 'near_high52w': ('high_52w', False),
        'high_div': ('div_yield_ttm', False), 'low_amount': ('amount_20d', True),
        'high_amihud': ('amihud_20d', False), 'low_pb': ('pb', True),
    }
    for name, (f, lb) in ideas.items():
        rule = RuleDef(id='x', factors={f: 1.0}, lower_better=[f] if lb else [], financials='none',
                       neutralize={'industry': 'plain', 'size_quintile': False}, rebalance='quarterly', top_n=25)
        exc, anns = [], []
        for y in [2023, 2024, 2025, 2026]:
            start, end = f'{y}-01-01', (f'{y}-12-18' if y == 2026 else f'{y}-12-31')
            sched = PL.build_schedule(pf, rule, cal, raw, start=pd.Timestamp(f'{y-1}-12-01'), end=pd.Timestamp(f'{y}-10-31'))
            sched = {d: w for d, w in sched.items() if start <= d <= end}
            res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
            p = PL.perf(res, start, end); bw = bench_stats('lm300500', start, end)
            exc.append((p['annual_return'] - bw['annual_return']) * 100); anns.append(p['annual_return'] * 100)
        print('%-13s 年均超额 %+6.1fpp | 年收益 %s | 跑赢 %d/4' % (
            name, np.mean(exc), [round(x, 1) for x in anns], sum(1 for x in exc if x > 0)), flush=True)

if __name__ == '__main__':
    main()
