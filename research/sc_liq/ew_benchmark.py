"""解析法等权基准（避免引擎对3000+标的的O(n²)撮合）。

季度等权：期初等权买入持有，期末按漂移权重精确计算换手与成本。
与引擎法在 lm 池对照验证后用于 sc 池。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.schema import CostProfile  # noqa: E402


def analytical_ew(bars, exec_dates, cost: CostProfile, start, end):
    """exec_dates: 调仓执行日列表（升序）。返回日频净值 Series。"""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    px = pd.DataFrame({c: df.set_index("date")["close"] for c, df in bars.items()}).sort_index()
    px = px[(px.index >= start) & (px.index <= end)]
    exec_dates = [pd.Timestamp(d) for d in exec_dates if start <= pd.Timestamp(d) <= end]
    if not exec_dates or exec_dates[0] > px.index[0]:
        exec_dates = [px.index[0]] + exec_dates
    nav = pd.Series(index=px.index, dtype=float)
    cur_nav = 1.0
    for i, d0 in enumerate(exec_dates):
        d1 = exec_dates[i + 1] if i + 1 < len(exec_dates) else px.index[-1] + pd.Timedelta(days=1)
        seg = px[(px.index >= d0) & (px.index < d1)]
        if len(seg) < 2:
            continue
        avail = seg.columns[seg.iloc[0].notna() & seg.iloc[-1].notna()]
        if len(avail) == 0:
            continue
        s = seg[avail]
        rel = s / s.iloc[0]
        daily = rel.mean(axis=1)
        r_end = rel.iloc[-1] - 1
        w_end = (1 + r_end) / (1 + r_end).sum()
        w_tgt = 1.0 / len(avail)
        buys = float((w_end - w_tgt).clip(lower=0).sum())
        sells = float((w_tgt - w_end).clip(lower=0).sum())
        buy_cost = buys * (cost.commission + cost.slippage + cost.transfer_fee)
        sell_cost = sells * (cost.commission + cost.slippage + cost.stamp_tax_sell + cost.transfer_fee)
        period_ret = float(daily.iloc[-1] - 1) - buy_cost - sell_cost
        nav.loc[seg.index] = cur_nav * daily
        cur_nav *= (1 + period_ret)
    return nav.dropna()


def perf_nav(nav):
    rets = nav.pct_change().dropna()
    total = nav.iloc[-1] / nav.iloc[0] - 1
    years = len(rets) / 252
    annual = (1 + total) ** (1 / years) - 1
    vol = rets.std() * np.sqrt(252)
    return {"total_return": float(total), "annual_return": float(annual),
            "sharpe": float((annual - 0.02) / vol) if vol > 0 else np.nan,
            "max_drawdown": float((nav / nav.cummax() - 1).min())}


if __name__ == "__main__":
    # 验证：lm 池解析法 vs 引擎法（引擎: 税行情+0.1%滑点, 2019-07起年化16.4%）
    from core.schema import load_costs
    lm_uni = pd.read_parquet(sorted((D.DATA / "universe" / "lm300500").glob("*.parquet"))[-1])
    bars = D.load_bars(lm_uni["code"].tolist(), "hfq_tax")
    cal = D.trading_calendar(bars)
    panel = pd.read_parquet(D.panel_path("lm300500"))
    qends = [t for t in panel["date"].unique() if pd.Timestamp(t).month in (3, 6, 9, 12)]
    exec_dates = []
    for t in sorted(qends):
        after = cal[cal > pd.Timestamp(t)]
        if len(after):
            exec_dates.append(after[0])
    cost = load_costs("standard")
    nav = analytical_ew(bars, exec_dates, cost, "2019-07-01", "2026-12-18")
    p = perf_nav(nav)
    print(f"[验证] lm解析法EW: 年化 {p['annual_return']*100:.1f}% 回撤 {p['max_drawdown']*100:.1f}% （引擎法对照: 16.4% / -26.2%）")