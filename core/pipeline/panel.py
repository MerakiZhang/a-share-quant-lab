"""PIT 研究面板构建：月末截面 × 法定披露截止日对齐。

财务数据只在法定披露截止日之后可用（一季报/年报 5-1、中报 9-1、三季报 11-1），
同日多期可用时取最新报告期；产出 TTM 每股收益、TTM 现金含量与后续 1/3/6 个月收益。

注意：面板当月行以月末日期占位（build_panel 的既有约定，不可改）。
"""
from datetime import datetime

import pandas as pd

from core import data as D
from core.domain.pit import avail_date, ttm_value
from core.domain.valuation import float_market_cap

REV_G = "营业总收入-同比增长"
PROFIT_G = "净利润-同比增长"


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
            e_ttm, o_ttm = ttm_value(eps_cum, c, q), ttm_value(ocf_cum, c, q)
            # 流通市值代理（core.domain.valuation，与实盘筛选同一公式）
            size = float_market_cap(p_raw, _num(hc.iloc[j]["volume"]), _num(dr.iloc[i]["换手率"]))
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
