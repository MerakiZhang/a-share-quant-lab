"""阶段3：akquant 策略回测 + walk-forward 样本外检验。

设计：
  - 信号：季度末（3/6/9/12月末）用 PIT 面板计算行业中性化因子得分，选 Top25 等权
  - 执行：信号日后首个交易日 rebalance_weights；涨停收盘股剔除（买不进近似）
  - 成本：佣金万2.5（最低5元）、印花税按历史税率表（卖出）、过户费0.001%、滑点0.1%
  - 规则：T+1、100股整手
  - walk-forward：测试年 2023/2024/2025/2026，训练窗=2019至测试年前一年，
    因子入选规则事先固定（3月行业中性 |IC|>=0.02 且对齐IR>=0.3，权重∝IR），
    每年用训练窗重新选因子定权重，测试年独立回测
  - 基准：股票池等权（同引擎同成本）+ 沪深300买入持有

运行：python backtest_strategy.py --mode all
"""
import argparse
import json
from pathlib import Path

import akquant as aq
import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "output"

FACTORS = {
    "roe": False, "cash_quality": False, "gross_margin": False,
    "rev_growth": False, "profit_growth": False,
    "pe_ttm": True, "pb": True,
}
REVISED = {"cash_quality": (0.40, False), "pb": (0.35, True), "pe_ttm": (0.25, True)}
TOP_N = 25
QUARTER_MONTHS = {3, 6, 9, 12}
COSTS = dict(
    initial_cash=1_000_000,
    commission_rate=0.00025,
    min_commission=5.0,
    stamp_tax_schedule=aq.CN_STOCK_STAMP_TAX_SCHEDULE,
    transfer_fee_rate=0.00001,
    slippage={"type": "percent", "value": 0.001},
    t_plus_one=True,
    lot_size=100,
    show_progress=False,
)


def load_bars():
    bars = {}
    for p in sorted((DATA / "hist_hfq_full").glob("*.parquet")):
        df = pd.read_parquet(p)
        if len(df) < 100:
            continue
        df = df.rename(columns=str.lower)
        bars[p.stem] = df[["date", "open", "high", "low", "close", "volume"]]
    return bars


def load_raw_close():
    raw = {}
    for p in (DATA / "hist_raw").glob("*.parquet"):
        df = pd.read_parquet(p)
        raw[p.stem] = df.set_index("日期")["收盘"].sort_index()
    return raw


def trading_calendar(bars):
    all_dates = set()
    for df in bars.values():
        all_dates.update(df["date"].tolist())
    return pd.DatetimeIndex(sorted(all_dates))


def limit_up_closed(code, date, raw_close):
    """近似：执行日收盘价封死涨停 -> 剔除（买不进）。"""
    s = raw_close.get(code)
    if s is None:
        return False
    i = s.index.searchsorted(date, side="right") - 1
    if i < 1 or (date - s.index[i]).days > 10:
        return False
    close, prev = float(s.iloc[i]), float(s.iloc[i - 1])
    if prev <= 0:
        return False
    if code.startswith(("30", "68")):
        pct = 0.20 if (code.startswith("68") or date >= pd.Timestamp("2020-08-24")) else 0.10
    else:
        pct = 0.10
    limit = round(prev * (1 + pct), 2)
    return close >= limit - 0.001


def neutral_scores(cs, weights):
    scores = pd.Series(0.0, index=cs.index)
    for f, (w, lb) in weights.items():
        x = cs[f].rank(pct=True)
        ind = cs["industry"].fillna("未知")
        x = x - x.groupby(ind).transform("mean")
        scores += w * (-x if lb else x)
    return scores


def build_schedule(panel, weights, calendar, raw_close, top_n=TOP_N,
                   start=None, end=None, equal_weight=False):
    """季度末信号 -> 次月首个交易日执行的目标权重表。"""
    schedule = {}
    for t, cs in panel.groupby("date"):
        if t.month not in QUARTER_MONTHS:
            continue
        if start is not None and t < start:
            continue
        if end is not None and t > end:
            continue
        after = calendar[calendar > t]
        if len(after) == 0:
            continue
        exec_date = after[0]
        if equal_weight:
            targets = {c: 1.0 / len(cs) for c in cs["code"]}
        else:
            d = cs.dropna(subset=list(weights))
            if len(d) < top_n:
                continue
            d = d.assign(score=neutral_scores(d, weights))
            d = d.sort_values("score", ascending=False)
            targets = {}
            for row in d.itertuples(index=False):
                if len(targets) >= top_n:
                    break
                if limit_up_closed(row.code, exec_date, raw_close):
                    continue
                targets[row.code] = 1.0 / top_n
        schedule[exec_date.strftime("%Y-%m-%d")] = targets
    return schedule


class ScheduleStrategy(aq.Strategy):
    """兼容旧调用；新代码用 make_strategy_cls（避免未声明参数警告）。"""

    def __init__(self, schedule=None, **kwargs):
        super().__init__(**kwargs)
        self._schedule = schedule or {}
        self._done = set()

    def on_cross_section(self, trading_date, timestamp):
        d = trading_date.isoformat() if hasattr(trading_date, "isoformat") else str(trading_date)[:10]
        if d in self._schedule and d not in self._done:
            self._done.add(d)
            self.rebalance_weights(self._schedule[d], liquidate_unmentioned=True)


def make_strategy_cls(schedule):
    class _ScheduleStrategy(aq.Strategy):
        def __init__(self):
            super().__init__()
            self._schedule = schedule
            self._done = set()

        def on_cross_section(self, trading_date, timestamp):
            d = trading_date.isoformat() if hasattr(trading_date, "isoformat") else str(trading_date)[:10]
            if d in self._schedule and d not in self._done:
                self._done.add(d)
                self.rebalance_weights(self._schedule[d], liquidate_unmentioned=True)

    return _ScheduleStrategy


def run_bt(bars, schedule, start, end, cash=None):
    data = {c: df for c, df in bars.items()}
    costs = dict(COSTS)
    if cash is not None:
        costs["initial_cash"] = cash
    res = aq.run_backtest(
        data=data, strategy=make_strategy_cls(schedule)(),
        start_time=start, end_time=end, **costs,
    )
    return res


def perf(res, start, end):
    eq = res.equity_curve_daily
    if isinstance(eq, pd.DataFrame):
        s = eq.iloc[:, 0]
    else:
        s = pd.Series(eq)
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
    sharpe = (annual - 0.02) / vol if vol > 0 else np.nan
    dd = (s / s.cummax() - 1).min()
    return {"total_return": float(total), "annual_return": float(annual),
            "sharpe": float(sharpe), "max_drawdown": float(dd), "n_days": n}


def train_weights(panel, train_end):
    """训练窗内按事先固定的规则选因子定权重（3月行业中性IC/IR）。"""
    train = panel[panel["date"] < train_end]
    stats = {}
    for f, lb in FACTORS.items():
        ics = []
        for t, cs in train.groupby("date"):
            d = cs[[f, "fwd_ret_3m", "industry"]].dropna(subset=[f, "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x = d[f].rank(pct=True)
            ind = d["industry"].fillna("未知")
            x = x - x.groupby(ind).transform("mean")
            ic = x.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic):
                ics.append(ic)
        if len(ics) < 12:
            continue
        s = pd.Series(ics)
        aligned = s * (-1 if lb else 1)
        ir = aligned.mean() / aligned.std() if aligned.std() > 0 else 0
        stats[f] = {"ic": float(s.mean()), "aligned_ir": float(ir)}
    picked = {f: v for f, v in stats.items()
              if v["aligned_ir"] >= 0.3 and abs(v["ic"]) >= 0.02}
    if not picked:
        return None, stats
    tot = sum(v["aligned_ir"] for v in picked.values())
    weights = {f: (v["aligned_ir"] / tot, FACTORS[f]) for f, v in picked.items()}
    return weights, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["full", "wf", "all"], default="all")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    panel = pd.read_parquet(DATA / "panel.parquet")
    bars = load_bars()
    raw_close = load_raw_close()
    calendar = trading_calendar(bars)
    print(f"[数据] {len(bars)} 只标的，日历 {calendar[0].date()} ~ {calendar[-1].date()}", flush=True)

    results = {}
    equity_curves = {}

    if args.mode in ("full", "all"):
        # 全区间参考回测（修订权重，样本内）
        sched = build_schedule(panel, REVISED, calendar, raw_close,
                               start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"))
        ew_sched = build_schedule(panel, REVISED, calendar, raw_close,
                                  start=pd.Timestamp("2019-01-01"), end=pd.Timestamp("2026-10-31"),
                                  equal_weight=True)
        print(f"[全区间] 调仓点 {len(sched)} 个，首个 {min(sched)}", flush=True)
        res = run_bt(bars, sched, "2019-01-01", "2026-12-18")
        results["full_revised"] = perf(res, "2019-04-01", "2026-12-18")
        equity_curves["full_revised"] = res.equity_curve_daily
        print("[全区间] 修订权重:", results["full_revised"], flush=True)
        res_ew = run_bt(bars, ew_sched, "2019-01-01", "2026-12-18", cash=100_000_000)
        results["full_ew"] = perf(res_ew, "2019-04-01", "2026-12-18")
        equity_curves["full_ew"] = res_ew.equity_curve_daily
        print("[全区间] 等权基准:", results["full_ew"], flush=True)

    if args.mode in ("wf", "all"):
        for year in [2023, 2024, 2025, 2026]:
            train_end = pd.Timestamp(f"{year}-01-01")
            weights, stats = train_weights(panel, train_end)
            wdesc = {f: round(w, 3) for f, (w, _) in weights.items()} if weights else "无因子达标->等权"
            print(f"[WF {year}] 训练选权: {wdesc}", flush=True)
            # 信号含上年12月末（训练数据），测试年首个交易日即满仓
            sig_start = pd.Timestamp(f"{year-1}-12-01")
            sig_end = pd.Timestamp(f"{year}-10-31")
            if weights:
                sched = build_schedule(panel, weights, calendar, raw_close,
                                       start=sig_start, end=sig_end)
            else:
                sched = build_schedule(panel, REVISED, calendar, raw_close,
                                       start=sig_start, end=sig_end, equal_weight=True)
            sched = {d: w for d, w in sched.items() if d.startswith(str(year))}
            end = f"{year}-12-18" if year == 2026 else f"{year}-12-31"
            res = run_bt(bars, sched, f"{year}-01-01", end)
            key = f"wf_{year}"
            results[key] = perf(res, f"{year}-01-01", end)
            results[key]["weights"] = wdesc
            equity_curves[key] = res.equity_curve_daily
            ew_sched = build_schedule(panel, REVISED, calendar, raw_close,
                                      start=sig_start, end=sig_end, equal_weight=True)
            ew_sched = {d: w for d, w in ew_sched.items() if d.startswith(str(year))}
            res_ew = run_bt(bars, ew_sched, f"{year}-01-01", end, cash=100_000_000)
            results[f"ew_{year}"] = perf(res_ew, f"{year}-01-01", end)
            print(f"[WF {year}] 策略: {results[key]}", flush=True)
            print(f"[WF {year}] 等权: {results[f'ew_{year}']}", flush=True)

    # 沪深300基准
    idx = pd.read_parquet(DATA / "index_000300.parquet")
    idx["date"] = pd.to_datetime(idx["date"])
    idx = idx.set_index("date").sort_index()
    for label, start, end in [("full", "2019-04-01", "2026-12-18")] + [
        (str(y), f"{y}-01-01", f"{y}-12-18" if y == 2026 else f"{y}-12-31") for y in [2023, 2024, 2025, 2026]
    ]:
        s = idx["close"][(idx.index >= pd.Timestamp(start)) & (idx.index <= pd.Timestamp(end))]
        if len(s) < 2:
            continue
        total = s.iloc[-1] / s.iloc[0] - 1
        years = len(s) / 252
        annual = (1 + total) ** (1 / years) - 1
        rets = s.pct_change().dropna()
        vol = rets.std() * np.sqrt(252)
        results[f"hs300_{label}"] = {
            "total_return": float(total), "annual_return": float(annual),
            "sharpe": float((annual - 0.02) / vol) if vol > 0 else np.nan,
            "max_drawdown": float((s / s.cummax() - 1).min()), "n_days": len(s),
        }

    (OUT / "backtest_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for k, eq in equity_curves.items():
        if isinstance(eq, pd.DataFrame):
            eq.to_csv(OUT / f"equity_{k}.csv", encoding="utf-8-sig")
        else:
            pd.Series(eq).to_csv(OUT / f"equity_{k}.csv", encoding="utf-8-sig")
    print("\n==== 汇总 ====", flush=True)
    print(json.dumps(results, ensure_ascii=False, indent=1, default=str), flush=True)


if __name__ == "__main__":
    main()