"""扩展因子库：月末面板上的价量类与基本面衍生因子。

原先分散在 research/ 下（factor_hunt/build_factors.py、sc_liq/pilot_validate.py），
由生产管道 pipelines/rebuild_panel.py 直接 import —— 造成「生产依赖研究」的分层倒置。
现统一收敛到 core，研究脚本改为反向调用本模块。

口径说明（方向见 research/factor_hunt/PREREG.md）：
价量：rev_5d, rev_20d, rev_60d, mom_3_1, mom_6_1, mom_12_1, vol_20d, vol_60d, vol_120d,
      downside_vol_60d, max_ret_20d, turnover_5d, turnover_20d, turnover_60d, turnover_trend,
      amount_20d, amihud_20d, high_52w, skew_60d, ln_size
基本面：bps, roe_ttm, eps_ttm_growth, div_yield_ttm
另产出 pass_base（该池生产筛选口径标记，不含 require_cols）。

注意：add_price_volume_factors 与 _build_tech 对 reversal_20d/vol_60d/turnover_20d
存在同名不同列的重复口径（sc 面板用前者命名、factor_hunt 用 rev_20d 等），
Phase 1 只做位置搬迁不做合并，合并属口径变更，留待 Phase 2。
"""
import numpy as np
import pandas as pd

from core import data as D
from core.filters import apply_filters
from core.pipeline import _num, quarter_ends
from core.schema import load_rule


def add_price_volume_factors(panel, codes):
    """月末时点的20日反转/60日波动/20日换手（与面板时点守卫一致：<=t且10日内）。"""
    rev, vol, to = {}, {}, {}
    for c in codes:
        hfq = pd.read_parquet(D.market_path(c, "hfq")).rename(columns=str.lower)
        raw = pd.read_parquet(D.market_path(c, "raw"))
        hfq["date"] = pd.to_datetime(hfq["date"])
        raw["日期"] = pd.to_datetime(raw["日期"])
        h = hfq.set_index("date").sort_index()
        r = raw.set_index("日期").sort_index()
        close = h["close"]
        ret = close.pct_change()
        rev[c] = (close / close.shift(20) - 1)
        vol[c] = ret.rolling(60).std()
        to[c] = r["换手率"].rolling(20).mean()

    def sample(series_map, c, t):
        s = series_map.get(c)
        if s is None:
            return np.nan
        i = s.index.searchsorted(t, side="right") - 1
        if i < 0 or (t - s.index[i]).days > 10:
            return np.nan
        v = s.iloc[i]
        return float(v) if pd.notna(v) else np.nan

    panel["reversal_20d"] = [sample(rev, r.code, r.date) for r in panel.itertuples()]
    panel["vol_60d"] = [sample(vol, r.code, r.date) for r in panel.itertuples()]
    panel["turnover_20d"] = [sample(to, r.code, r.date) for r in panel.itertuples()]
    return panel


def _daily_series(code):
    hp, rp = D.market_path(code, "hfq"), D.market_path(code, "raw")
    if not (hp.exists() and rp.exists()):
        return None
    h = pd.read_parquet(hp).rename(columns=str.lower)
    r = pd.read_parquet(rp)
    h["date"] = pd.to_datetime(h["date"])
    r["日期"] = pd.to_datetime(r["日期"])
    h = h.set_index("date").sort_index()
    r = r.set_index("日期").sort_index()
    close = h["close"]
    ret = close.pct_change()
    raw_close = r["收盘"].reindex(h.index)
    to = r["换手率"].reindex(h.index)
    amount = raw_close * h["volume"]
    return close, ret, raw_close, to, amount, h


def _build_tech(code):
    d = _daily_series(code)
    if d is None:
        return {}
    close, ret, raw_close, to, amount, h = d
    out = {
        "rev_5d": close / close.shift(5) - 1,
        "rev_20d": close / close.shift(20) - 1,
        "rev_60d": close / close.shift(60) - 1,
        "mom_3_1": close.shift(21) / close.shift(63) - 1,
        "mom_6_1": close.shift(21) / close.shift(126) - 1,
        "mom_12_1": close.shift(21) / close.shift(252) - 1,
        "vol_20d": ret.rolling(20).std(),
        "vol_60d": ret.rolling(60).std(),
        "vol_120d": ret.rolling(120).std(),
        "downside_vol_60d": np.sqrt((ret.clip(upper=0) ** 2).rolling(60, min_periods=20).mean()),
        "max_ret_20d": ret.rolling(20).max(),
        "turnover_5d": to.rolling(5).mean(),
        "turnover_20d": to.rolling(20).mean(),
        "turnover_60d": to.rolling(60).mean(),
        "amount_20d": amount.rolling(20).mean(),
        "amihud_20d": (ret.abs() / amount.replace(0, np.nan)).rolling(20).mean(),
        "high_52w": close / h["high"].rolling(252, min_periods=120).max(),
        "skew_60d": ret.rolling(60).skew(),
    }
    out["turnover_trend"] = out["turnover_5d"] / out["turnover_60d"]
    return out


def _dividend_yield(panel):
    """trailing 12m 每股分红 / 当前价：基于 ex_date ≤ t 且 > t-365 的除息事件。"""
    dv = pd.read_parquet(D.fundamental_path("dividends"))
    dv["代码"] = dv["代码"].astype(str)
    dv["ex_date"] = pd.to_datetime(dv["ex_date"])
    by_code = {}
    for c, g in dv.sort_values("ex_date").groupby("代码"):
        g = g.drop_duplicates("ex_date", keep="last")
        by_code[c] = (g["ex_date"].values.astype("datetime64[D]"),
                      np.concatenate([[0.0], np.cumsum(g["dps"].astype(float).values)]))
    out = np.full(len(panel), np.nan)
    dates = pd.to_datetime(panel["date"]).values.astype("datetime64[D]")
    codes = panel["code"].astype(str).values
    prices = panel["price"].values.astype(float) if "price" in panel else np.full(len(panel), np.nan)
    for i in range(len(panel)):
        item = by_code.get(codes[i])
        if item is None or not np.isfinite(prices[i]) or prices[i] <= 0:
            continue
        exd, cums = item
        t = dates[i]
        hi = np.searchsorted(exd, t, side="right")
        lo = np.searchsorted(exd, t - np.timedelta64(365, "D"), side="right")
        dps12 = cums[hi] - cums[lo]
        if dps12 > 0:
            out[i] = dps12 / prices[i]
    return out


def compute_extended_factors(pool, rule_id, out_path=None):
    """在池面板上追加扩展因子列并返回。

    out_path 给定时写出 parquet（研究产物，路径由调用方决定——core 不感知 research/ 目录）。
    """
    base = pd.read_parquet(D.panel_path(pool))
    codes = sorted(base["code"].unique())
    tech = {}
    for c in codes:
        tech[c] = _build_tech(c)
    tech_cols = list(next(iter(tech.values())).keys()) if tech else []

    def sample(series, c, t):
        s = tech.get(c, {}).get(series) if c in tech else None
        if s is None:
            return np.nan
        i = s.index.searchsorted(t, side="right") - 1
        if i < 0 or (t - s.index[i]).days > 10:
            return np.nan
        v = s.iloc[i]
        return float(v) if pd.notna(v) else np.nan

    rows_codes = base["code"].values
    rows_dates = base["date"].values
    for col in tech_cols:
        base[col] = [sample(col, rows_codes[i], pd.Timestamp(rows_dates[i])) for i in range(len(base))]

    # 基本面衍生：bps → roe_ttm；eps_ttm 同比；股息率
    bps_map = {}
    for q in quarter_ends():
        df = pd.read_parquet(D.fundamental_path(f"yjbb_{q}"))
        df["股票代码"] = df["股票代码"].astype(str)
        for c, v in zip(df["股票代码"], df["每股净资产"]):
            bps_map.setdefault(c, {})[q] = _num(v)
    base["bps"] = [bps_map.get(c, {}).get(q) for c, q in zip(base["code"], base["report_q"])]
    base["roe_ttm"] = base["eps_ttm"] / base["bps"].where(base["bps"] > 0)
    s = base.sort_values(["code", "date"])
    prev_eps = s.groupby("code")["eps_ttm"].shift(12)
    base["eps_ttm_growth"] = (s["eps_ttm"] / prev_eps.where(prev_eps > 0) - 1).reindex(base.index)
    base["div_yield_ttm"] = _dividend_yield(base)
    base["ln_size"] = np.log(base["size"].where(base["size"] > 0))

    # 生产筛选标记（该池规则 filters；含 require_cols 之前的基础排雷）
    rule = load_rule(rule_id)
    f = dict(rule.filters)
    f.pop("require_cols", None)
    d = base.copy()
    if "amount" not in d:
        d["amount"] = d["size"] * d["turnover"] / 100.0
    if "market_cap" not in d:
        d["market_cap"] = d["size"]
    keep_idx = apply_filters(d, f, rule.factors).index
    base["pass_base"] = base.index.isin(keep_idx)
    if out_path is not None:
        base.to_parquet(out_path, index=False)
    tail = f"，已写 {out_path}" if out_path is not None else ""
    print(f"[{pool}] {len(base)} 行，pass_base {int(base['pass_base'].sum())}，"
          f"因子列 {len(tech_cols) + 24}{tail}", flush=True)
    return base
