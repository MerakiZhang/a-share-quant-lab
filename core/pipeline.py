"""通用研究/回测流水线：PIT面板 → 因子验证 → WF选权 → 调度 → akquant回测。

全部以 (pool, rule) 参数化，池子/规则差异只来自配置。
"""
from datetime import datetime

import akquant as aq
import numpy as np
import pandas as pd

from core import data as D
from core.factors import apply_rule_score, composite, fin_mask
from core.schema import CostProfile, RuleDef

QUARTER_MONTHS = {3, 6, 9, 12}
REV_G = "营业总收入-同比增长"
PROFIT_G = "净利润-同比增长"


# ---------- PIT ----------
def avail_date(q):
    y, m = int(q[:4]), int(q[4:6])
    if m == 3:
        return pd.Timestamp(y, 5, 1)
    if m == 6:
        return pd.Timestamp(y, 9, 1)
    if m == 9:
        return pd.Timestamp(y, 11, 1)
    return pd.Timestamp(y + 1, 5, 1)


def latest_report_date(today=None):
    today = today or datetime.now().date()
    y, m = today.year, today.month
    cands = []
    for yy in (y - 1, y):
        for mm, dd, am, ay in [(3, 31, 5, yy), (6, 30, 9, yy), (9, 30, 11, yy), (12, 31, 5, yy + 1)]:
            if (ay, am) <= (y, m):
                cands.append((f"{yy}{mm:02d}{dd}", (ay, am)))
    return max(cands, key=lambda x: (x[1], x[0]))[0]


def quarter_ends():
    qs = sorted(p.stem.replace("yjbb_", "") for p in D.fundamental_path("").parent.glob("yjbb_*.parquet"))
    return qs


def _num(x):
    if x is None:
        return None
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return float(x)


# ---------- 面板 ----------
def build_panel(pool_id, codes, start="2019-01-31", end=None):
    qs = quarter_ends()
    avail = {q: avail_date(q) for q in qs}
    fin, eps_cum, ocf_cum = {}, {}, {}
    for q in qs:
        df = pd.read_parquet(D.fundamental_path(f"yjbb_{q}"))
        df["股票代码"] = df["股票代码"].astype(str)
        for rec in df.to_dict("records"):
            c = rec["股票代码"]
            fin.setdefault(c, {})[q] = rec
            eps_cum.setdefault(c, {})[q] = _num(rec["每股收益"])
            ocf_cum.setdefault(c, {})[q] = _num(rec["每股经营现金流量"])

    def _ttm(cum, c, q):
        e = cum.get(c, {})
        y, m = int(q[:4]), int(q[4:6])
        cur = e.get(q)
        if cur is None:
            return None
        if m == 12:
            return cur
        pa, ps = e.get(f"{y-1}1231"), e.get(f"{y-1}{q[4:]}")
        if pa is None or ps is None:
            return None
        return cur + pa - ps

    raw, hfq = {}, {}
    for c in codes:
        pr, pf = D.market_path(c, "raw"), D.market_path(c, "hfq")
        if not (pr.exists() and pf.exists()):
            continue
        dr = pd.read_parquet(pr)
        df_ = pd.read_parquet(pf).rename(columns=str.lower)
        dr["日期"] = pd.to_datetime(dr["日期"])
        df_["date"] = pd.to_datetime(df_["date"])
        raw[c] = dr.set_index("日期").sort_index()
        hfq[c] = df_.set_index("date").sort_index()

    end = end or pd.Timestamp(datetime.now().date()) + pd.offsets.MonthEnd(0)
    month_ends = pd.date_range(start, end, freq="ME")
    rows = []
    for t in month_ends:
        t2, t3, t6 = (t + pd.offsets.MonthEnd(k) for k in (1, 3, 6))
        for c, dr in raw.items():
            i = dr.index.searchsorted(t, side="right") - 1
            if i < 0 or (t - dr.index[i]).days > 10:
                continue
            hc = hfq[c]
            j = hc.index.searchsorted(t, side="right") - 1
            if j < 0 or (t - hc.index[j]).days > 10:
                continue
            p_raw = float(dr.iloc[i]["收盘"])
            p_t = float(hc.iloc[j]["close"])
            if p_raw <= 0 or p_t <= 0:
                continue

            def fwd(target):
                k = hc.index.searchsorted(target, side="right") - 1
                if k < 0 or (target - hc.index[k]).days > 10:
                    return None
                p = float(hc.iloc[k]["close"])
                return p / p_t - 1.0 if p > 0 else None

            usable = [q for q in fin.get(c, {}) if avail[q] <= t]
            if not usable:
                continue
            q = max(usable)
            r = fin[c][q]
            bps, eps, ocf = _num(r["每股净资产"]), _num(r["每股收益"]), _num(r["每股经营现金流量"])
            e_ttm, o_ttm = _ttm(eps_cum, c, q), _ttm(ocf_cum, c, q)
            # 流通市值代理：raw换手率 + hfq成交量 → 流通股本 × 不复权价
            size = None
            to = _num(dr.iloc[i]["换手率"])
            vol = _num(hc.iloc[j]["volume"])
            if to and to > 0 and vol and vol > 0:
                size = p_raw * (vol / (to / 100.0))
            rows.append({
                "date": t, "code": c, "name": r["股票简称"], "industry": r["所处行业"],
                "report_q": q, "price": p_raw,
                "fwd_ret_1m": fwd(t2), "fwd_ret_3m": fwd(t3), "fwd_ret_6m": fwd(t6),
                "roe": _num(r["净资产收益率"]), "rev_growth": _num(r[REV_G]),
                "profit_growth": _num(r[PROFIT_G]), "gross_margin": _num(r["销售毛利率"]),
                "cash_quality": (ocf / eps) if (eps and eps > 0 and ocf is not None) else None,
                "cash_quality_ttm": (o_ttm / e_ttm) if (e_ttm and e_ttm > 0 and o_ttm is not None) else None,
                "eps_ttm": e_ttm,
                "pb": p_raw / bps if (bps and bps > 0) else None,
                "pe_ttm": p_raw / e_ttm if (e_ttm and e_ttm > 0) else None,
                "turnover": _num(dr.iloc[i]["换手率"]),
                "size": size,
            })
    panel = pd.DataFrame(rows)
    p = D.panel_path(pool_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(p, index=False)
    print(f"[面板:{pool_id}] {len(panel)} 行，{panel['code'].nunique()} 只，"
          f"{panel['date'].min().date()} ~ {panel['date'].max().date()}", flush=True)
    return panel


# ---------- 验证 ----------
def ic_stats(ic_s, lower_better=False):
    aligned = ic_s * (-1 if lower_better else 1)
    std = ic_s.std()
    return {"n": len(ic_s), "ic_mean": float(ic_s.mean()),
            "ir": float(ic_s.mean() / std) if std > 0 else np.nan,
            "pos_rate": float((aligned > 0).mean()),
            "t_stat": float(ic_s.mean() / std * np.sqrt(len(ic_s))) if std > 0 else np.nan}


def factor_ic(panel, col, lower_better=False, quarterly_only=True, horizon="fwd_ret_3m", neutral="plain"):
    from core.factors import neutral_rank
    ics = []
    for t, cs in panel.groupby("date"):
        if quarterly_only and t.month not in QUARTER_MONTHS:
            continue
        d = cs[[col, horizon, "industry"]].dropna(subset=[col, horizon])
        if len(d) < 30:
            continue
        x = neutral_rank(d, col, neutral) if neutral != "raw" else d[col].rank(pct=True)
        ic = x.corr(d[horizon].rank())
        if not pd.isna(ic):
            ics.append(ic)
    return ic_stats(pd.Series(ics), lower_better), pd.Series(ics)


def train_weights(panel, candidates, train_end, ic_min=0.02, ir_min=0.3):
    """WF选权：不重叠季末采样，|IC|>=ic_min 且对齐IR>=ir_min，权重∝IR。"""
    train = panel[(panel["date"] < train_end) & panel["date"].dt.month.isin(sorted(QUARTER_MONTHS))]
    stats = {}
    for f, lb in candidates.items():
        st, _ = factor_ic(train, f, lb, quarterly_only=True)
        if st["n"] >= 6:
            stats[f] = st
    picked = {f: s for f, s in stats.items()
              if s["ir"] * (-1 if candidates[f] else 1) >= ir_min and abs(s["ic_mean"]) >= ic_min}
    if not picked:
        return None, stats
    aligned = {f: s["ir"] * (-1 if candidates[f] else 1) for f, s in picked.items()}
    tot = sum(aligned.values())
    return {f: aligned[f] / tot for f in picked}, stats


# ---------- 调度与回测 ----------
def load_raw_close(codes=None):
    raw = {}
    if codes is None:
        paths = (D.DATA / "market").glob("*/raw.parquet")
    else:
        paths = [D.market_path(c, "raw") for c in codes]
    for p in paths:
        if p.exists():
            df = pd.read_parquet(p)
            raw[p.parent.name] = df.set_index("日期")["收盘"].sort_index()
    return raw


def limit_up_closed(code, date, raw_close):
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
    return close >= round(prev * (1 + pct), 2) - 0.001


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
                if limit_up_closed(row.code, exec_date, raw_close):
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