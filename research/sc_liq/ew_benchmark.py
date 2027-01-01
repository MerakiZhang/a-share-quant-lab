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

from core.config import paths  # noqa: E402
from core import data as D  # noqa: E402
from core.schema import CostProfile  # noqa: E402


def analytical_ew(bars, exec_dates, cost: CostProfile, start, end):
    """季度等权基准（解析法）：持有期内权重随涨跌漂移、在 exec_dates 收盘重置等权并扣换手成本。

    2026-12-26 修复：旧实现每段从段首收盘重新计价，漏掉了"上一段末 → 下一段首"的跨段收益
    （如 2024 国庆后首日暴涨缺口被整段漏算，sc 2024 基准被低估约 10pp）。现按日连续计净值，
    只在 exec_date 重置权重，跨段收益完整纳入。
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    px = pd.DataFrame({c: df.set_index("date")["close"] for c, df in bars.items()}).sort_index()
    px = px[(px.index >= start) & (px.index <= end)]
    if len(px) < 2:
        return pd.Series(dtype=float)
    exec_set = set(pd.Timestamp(d) for d in exec_dates)
    ret = px.pct_change().fillna(0.0)
    w = pd.Series(0.0, index=px.columns)
    v0 = px.iloc[0].notna()
    w[v0] = 1.0 / max(int(v0.sum()), 1)
    first = True
    nav, val = [], 1.0
    for dt in px.index:
        r = ret.loc[dt]
        g = float((w * (1 + r)).sum())
        if g <= 0:
            g = 1.0
        val *= g
        w = w * (1 + r) / g
        if dt in exec_set and not first:
            valid = px.loc[dt].notna()
            w_tgt = pd.Series(0.0, index=px.columns)
            w_tgt[valid] = 1.0 / max(int(valid.sum()), 1)
            buys = float((w_tgt - w).clip(lower=0).sum())
            sells = float((w - w_tgt).clip(lower=0).sum())
            c = (buys * (cost.commission + cost.slippage + cost.transfer_fee)
                 + sells * (cost.commission + cost.slippage + cost.stamp_tax_sell + cost.transfer_fee))
            val *= (1.0 - c)
            w = w_tgt
        nav.append(val)
        first = False
    return pd.Series(nav, index=px.index)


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
    lm_uni = pd.read_parquet(sorted((paths.current().data / "universe" / "lm300500").glob("*.parquet"))[-1])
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