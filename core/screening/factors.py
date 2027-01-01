"""筛选共享因子：TTM 映射与最新时点价量因子。

两种截面模式（快照 / asof）共用本模块，保证因子口径一致。
"""
import numpy as np
import pandas as pd

from core import data as D
from core.domain.pit import ttm_value
from core.domain.valuation import float_market_cap
from core.pipeline import _num, quarter_ends


def ttm_map(codes, rq):
    """从仓库财报季计算各 code 在 rq 期的 TTM EPS/OCF。"""
    eps, ocf = {}, {}
    for q in quarter_ends():
        df = pd.read_parquet(D.fundamental_path(f"yjbb_{q}"))
        df["股票代码"] = df["股票代码"].astype(str)
        df = df[df["股票代码"].isin(codes)]
        for rec in df.to_dict("records"):
            c = rec["股票代码"]
            eps.setdefault(c, {})[q] = _num(rec["每股收益"])
            ocf.setdefault(c, {})[q] = _num(rec["每股经营现金流量"])

    return ({c: ttm_value(eps, c, rq) for c in codes},
            {c: ttm_value(ocf, c, rq) for c in codes})


def price_volume(codes, needed):
    """最新时点价量因子：20日换手/20日反转/60日波动/流通市值代理。"""
    rows = {}
    for c in codes:
        hp, rp = D.market_path(c, "hfq"), D.market_path(c, "raw")
        if not (hp.exists() and rp.exists()):
            continue
        h = pd.read_parquet(hp)
        r = pd.read_parquet(rp)
        hh = h.set_index("date").sort_index()
        rr = r.set_index("日期").sort_index()
        close = hh["close"]
        to = rr["换手率"]
        if len(close) < 61 or len(to) < 21:
            continue
        ret = close.pct_change()
        row = {}
        if "turnover_20d" in needed:
            row["turnover_20d"] = float(to.iloc[-20:].mean())
        if "reversal_20d" in needed:
            row["reversal_20d"] = float(close.iloc[-1] / close.iloc[-21] - 1)
        if "vol_60d" in needed:
            row["vol_60d"] = float(ret.iloc[-60:].std())
        if "size" in needed:
            row["size"] = float_market_cap(float(rr["收盘"].iloc[-1]),
                                           float(hh["volume"].iloc[-1]),
                                           float(to.iloc[-1]))
        if "amount_20d" in needed or "amihud_20d" in needed:
            rc = rr["收盘"].reindex(close.index)
            amt = (rc * hh["volume"]).astype(float)
            if "amount_20d" in needed:
                row["amount_20d"] = float(amt.iloc[-20:].mean())
            if "amihud_20d" in needed:
                row["amihud_20d"] = float((ret.abs() / amt.replace(0, np.nan)).iloc[-20:].mean())
        rows[c] = row
    return pd.DataFrame.from_dict(rows, orient="index")
