"""回测：调度生成 + akquant 适配 + 绩效。

akquant 依赖收敛在本模块——其余研究代码不直接接触回测引擎，
将来换引擎只需改这里。

口径：信号在月末 T 出，执行在下一交易日；剔除执行日涨停股；
基准为池内等权再平衡；成本来自 CostProfile，印花税用交易所历史税率表。
"""
import akquant as aq
import numpy as np
import pandas as pd

from core.config import paths
from core import data as D
from core.domain.limits import limit_up_closed
from core.factors import apply_rule_score
from core.pipeline.validation import QUARTER_MONTHS
from core.schema import CostProfile, RuleDef


def load_raw_close(codes=None):
    raw = {}
    if codes is None:
        files = (paths.current().data / "market").glob("*/raw.parquet")
    else:
        files = [D.market_path(c, "raw") for c in codes]
    for p in files:
        if p.exists():
            df = pd.read_parquet(p)
            raw[p.parent.name] = df.set_index("日期")["收盘"].sort_index()
    return raw


def build_schedule(panel, rule, calendar, raw_close, start=None, end=None,
                   weights_override=None, equal_weight=False, top_n=None):
    n = top_n or rule.top_n
    months = QUARTER_MONTHS if rule.rebalance == "quarterly" else set(range(1, 13))
    factors = weights_override or rule.factors
    lb = [f for f in factors if f in rule.lower_better]
    schedule = {}
    for t, cs in panel.groupby("date"):
        if t.month not in months:
            continue
        if (start is not None and t < start) or (end is not None and t > end):
            continue
        after = calendar[calendar > t]
        if len(after) == 0:
            continue
        exec_date = after[0]
        if equal_weight:
            targets = {c: 1.0 / len(cs) for c in cs["code"]}
        else:
            tmp = RuleDef(id=rule.id, factors=factors, lower_better=lb,
                          financials=rule.financials, neutralize=rule.neutralize, top_n=n)
            d = apply_rule_score(cs, tmp).dropna(subset=["score"])
            if len(d) < n:
                continue
            d = d.sort_values("score", ascending=False)
            targets = {}
            for row in d.itertuples(index=False):
                if len(targets) >= n:
                    break
                if limit_up_closed(row.code, exec_date, raw_close, name=getattr(row, "name", None)):
                    continue
                targets[row.code] = 1.0 / n
        schedule[exec_date.strftime("%Y-%m-%d")] = targets
    return schedule


def make_strategy_cls(schedule):
    class _S(aq.Strategy):
        def __init__(self):
            super().__init__()
            self._schedule = schedule
            self._done = set()

        def on_cross_section(self, trading_date, timestamp):
            d = trading_date.isoformat() if hasattr(trading_date, "isoformat") else str(trading_date)[:10]
            if d in self._schedule and d not in self._done:
                self._done.add(d)
                self.rebalance_weights(self._schedule[d], liquidate_unmentioned=True)

    return _S


def run_backtest(bars, schedule, cost: CostProfile, start, end, cash=1_000_000):
    res = aq.run_backtest(
        data=bars, strategy=make_strategy_cls(schedule)(),
        start_time=start, end_time=end,
        initial_cash=cash, commission_rate=cost.commission, min_commission=cost.min_commission,
        stamp_tax_schedule=aq.CN_STOCK_STAMP_TAX_SCHEDULE, transfer_fee_rate=cost.transfer_fee,
        slippage={"type": "percent", "value": cost.slippage},
        volume_limit_pct=cost.volume_limit_pct, t_plus_one=cost.t_plus_one,
        lot_size=cost.lot_size, show_progress=False,
    )
    return res


def perf(res, start, end):
    eq = res.equity_curve_daily
    s = eq.iloc[:, 0] if isinstance(eq, pd.DataFrame) else pd.Series(eq)
    s = s.sort_index()
    if getattr(s.index, "tz", None) is not None:
        s.index = s.index.tz_localize(None)
    s = s[(s.index >= pd.Timestamp(start)) & (s.index <= pd.Timestamp(end))]
    rets = s.pct_change().dropna()
    n = len(rets)
    total = s.iloc[-1] / s.iloc[0] - 1
    years = n / 252
    annual = (1 + total) ** (1 / years) - 1 if years > 0 else np.nan
    vol = rets.std() * np.sqrt(252)
    return {"total_return": float(total), "annual_return": float(annual),
            "sharpe": float((annual - 0.02) / vol) if vol > 0 else np.nan,
            "max_drawdown": float((s / s.cummax() - 1).min()), "n_days": n}
