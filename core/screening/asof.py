"""asof 模式截面：按指定截止日从历史日线重建截面。

用途：调仓日「T-1 数据出信号」——与回测"月末T出信号、T+1执行"一致，
避免同日收盘既做因子输入又做成交价。

口径：
- price = raw 未复权收盘（≤ref）
- amount = price × volume（volume 为股数）
- market_cap = 流通市值代理（与研究面板 size 同公式）；换手率不可用时回退为
  price × 总股本（总股本由快照 总市值/最新价 反推，假定近期不变）
- pb / pe_ttm 由 rq 期 bps / eps_ttm 合成
"""
import numpy as np
import pandas as pd

from core import data as D
from core.domain.valuation import float_market_cap
from core.screening.factors import ttm_map


def asof_market(codes, ref, shares_map, pv_needed):
    rows = {}
    ref = pd.Timestamp(ref)
    for c in codes:
        hp, rp = D.market_path(c, "hfq"), D.market_path(c, "raw")
        if not (hp.exists() and rp.exists()):
            continue
        h = pd.read_parquet(hp).rename(columns=str.lower)
        r = pd.read_parquet(rp)
        r["日期"] = pd.to_datetime(r["日期"])
        h["date"] = pd.to_datetime(h["date"])
        r = r[r["日期"] <= ref].sort_values("日期")
        h = h[h["date"] <= ref].sort_values("date")
        if len(r) == 0 or len(h) == 0:
            continue
        price = float(r["收盘"].iloc[-1])
        to_series = r.set_index("日期")["换手率"].dropna()
        vol = float(h["volume"].iloc[-1])
        # 市值口径与研究面板一致：流通市值代理（core.domain.valuation，与面板 size 同公式）。
        # （2026-12-26 第三轮审核：生产此前用总市值、研究用流通市值代理，小盘约 4.7% 股票边界不一致）
        t_last = float(to_series.iloc[-1]) if len(to_series) else float("nan")
        fm = float_market_cap(price, vol, t_last)
        row = {"price": price,
               "amount": price * vol if vol and vol > 0 else float("nan")}
        # 换手率不可用时**不再回退到今日总股本**（2027-01-01 审计）：shares_map 由
        # 当前快照的 总市值/最新价 反推，用于历史 asof 日期属前视。改为一律置 NaN，
        # 让 min_market_cap 筛选剔除该股——宁可少一只，不可用了未来信息。
        row["market_cap"] = float(fm) if pd.notna(fm) else float("nan")
        close = h.set_index("date")["close"]
        if len(close) >= 61 and len(to_series) >= 21:
            ret = close.pct_change()
            if "turnover_20d" in pv_needed:
                row["turnover_20d"] = float(to_series.iloc[-20:].mean())
            if "reversal_20d" in pv_needed:
                row["reversal_20d"] = float(close.iloc[-1] / close.iloc[-21] - 1)
            if "vol_60d" in pv_needed:
                row["vol_60d"] = float(ret.iloc[-60:].std())
            if "size" in pv_needed:
                row["size"] = row["market_cap"]  # 同公式：流通市值代理（与研究面板 size 对齐）
            if "amount_20d" in pv_needed or "amihud_20d" in pv_needed:
                rc = r.set_index("日期")["收盘"].reindex(close.index)
                amt = (rc * h.set_index("date")["volume"]).astype(float)
                if "amount_20d" in pv_needed:
                    row["amount_20d"] = float(amt.iloc[-20:].mean())
                if "amihud_20d" in pv_needed:
                    row["amihud_20d"] = float((ret.abs() / amt.replace(0, np.nan)).iloc[-20:].mean())
        rows[c] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def build_asof_cross_section(spot, yjbb, uni, pv_needed, rq, ref):
    s = spot.copy()
    s["代码"] = s["代码"].astype(str)
    s = s[s["代码"].isin(set(uni["code"]))]
    p0 = pd.to_numeric(s["最新价"], errors="coerce")
    c0 = pd.to_numeric(s["总市值"], errors="coerce")
    shares_map = {cd: float(cv) / float(pv) for cd, pv, cv in zip(s["代码"], p0, c0)
                  if pd.notna(pv) and pv > 0 and pd.notna(cv) and cv > 0}
    mk = asof_market(s["代码"].tolist(), ref, shares_map, pv_needed)
    mk = mk.rename_axis("代码").reset_index()
    y = yjbb.copy()
    y["股票代码"] = y["股票代码"].astype(str)
    df = mk.merge(y, left_on="代码", right_on="股票代码", how="inner")
    df["name"] = df["股票简称"]
    df["industry"] = df["所处行业"]
    df["eps"] = pd.to_numeric(df["每股收益"], errors="coerce")
    df["ocf_ps"] = pd.to_numeric(df["每股经营现金流量"], errors="coerce")
    bps = pd.to_numeric(df["每股净资产"], errors="coerce")
    df["pb"] = df["price"] / bps.where(bps > 0)
    df["cash_quality"] = df["ocf_ps"] / df["eps"].where(df["eps"] > 0)
    codes = set(df["代码"])
    eps_ttm, ocf_ttm = ttm_map(codes, rq)
    df["eps_ttm"] = [eps_ttm.get(c) for c in df["代码"]]
    df["cash_quality_ttm"] = [
        (ocf_ttm[c] / eps_ttm[c]) if (eps_ttm.get(c) and eps_ttm[c] > 0 and ocf_ttm.get(c) is not None) else float("nan")
        for c in df["代码"]
    ]
    df["pe_ttm"] = df["price"] / df["eps_ttm"].where(df["eps_ttm"] > 0)
    df["pe"] = df["pe_ttm"]
    return df
