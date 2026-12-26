"""通用实盘筛选：screen(pool, rule) → 候选池 + 目标权重。

规则差异全部来自 RuleDef；base_rule_id 仅用于 lm_v3 对旧实现的兼容回归。
"""
from datetime import date, datetime

import numpy as np
import pandas as pd

from core import data as D
from core.factors import apply_rule_score
from core.filters import apply_filters
from core.pipeline import latest_report_date, quarter_ends, _num
from core.schema import load_rule
from pipelines.universe import resolve


def _ttm_map(codes, rq):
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

    def ttm(cum, c):
        e = cum.get(c, {})
        y, m = int(rq[:4]), int(rq[4:6])
        cur = e.get(rq)
        if cur is None:
            return None
        if m == 12:
            return cur
        pa, ps = e.get(f"{y-1}1231"), e.get(f"{y-1}{rq[4:]}")
        if pa is None or ps is None:
            return None
        return cur + pa - ps

    return {c: ttm(eps, c) for c in codes}, {c: ttm(ocf, c) for c in codes}


def _price_volume(codes, needed):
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
            t = float(to.iloc[-1])
            v = float(hh["volume"].iloc[-1])
            raw_close = float(rr["收盘"].iloc[-1])
            row["size"] = raw_close * (v / (t / 100)) if t > 0 and v > 0 else float("nan")
        if "amount_20d" in needed or "amihud_20d" in needed:
            rc = rr["收盘"].reindex(close.index)
            amt = (rc * hh["volume"]).astype(float)
            if "amount_20d" in needed:
                row["amount_20d"] = float(amt.iloc[-20:].mean())
            if "amihud_20d" in needed:
                row["amihud_20d"] = float((ret.abs() / amt.replace(0, np.nan)).iloc[-20:].mean())
        rows[c] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def _asof_market(codes, ref, shares_map, pv_needed):
    """按 ref（含）截断的历史截面 + 价量因子（口径对齐研究面板）。

    price=raw不复权收盘(≤ref)；amount=price×volume（volume为股数）；
    market_cap=price×总股本（总股本由快照 总市值/最新价 反推，假定近期不变）；
    pb/pe_ttm 由调用方用 rq 期 bps/eps_ttm 合成。用于调仓日"T-1 数据出信号"。
    """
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
        # 市值口径与研究面板一致：流通市值代理 = 收盘价 ×（成交量 / 换手率）——与面板 size 同公式。
        # （2026-12-26 第三轮审核：生产此前用总市值、研究用流通市值代理，小盘约 4.7% 股票边界不一致）
        t_last = float(to_series.iloc[-1]) if len(to_series) else float("nan")
        fm = price * (vol / (t_last / 100.0)) if (t_last and t_last > 0 and vol and vol > 0) else float("nan")
        row = {"price": price,
               "amount": price * vol if vol and vol > 0 else float("nan")}
        sh = shares_map.get(c)
        row["market_cap"] = float(fm) if pd.notna(fm) else (price * sh if (sh and sh > 0) else float("nan"))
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


def screen(pool_id, rule_id, base_rule_id=None, write=True, spot_df=None, top_n=None, asof_date=None):
    """spot_df: 可选冻结快照（回归测试用）；top_n: 组合级持仓数覆盖（缺省用规则值）。
    asof_date: 信号数据截止日（如调仓日的上一交易日）——按该日收盘重建截面，
    与回测"月末T出信号、T+1执行"一致，避免同日收盘既做因子输入又做成交价。None=用最新快照。
    """
    rule = load_rule(rule_id)
    n = top_n or rule.top_n
    if spot_df is not None:
        spot, spot_meta = spot_df, {"source": "frozen_fixture", "fetched_at": "fixture"}
    else:
        spot, spot_meta = D.get_spot()
    asof_ts = pd.Timestamp(asof_date).date() if asof_date else None
    rq = latest_report_date(asof_ts) if asof_ts else latest_report_date()
    yjbb = D.get_yjbb(rq)
    uni = resolve(pool_id, save=write)  # 只读调用（write=False）不落盘池快照

    pv_needed = {"turnover_20d", "reversal_20d", "vol_60d", "size", "amount_20d", "amihud_20d"} & set(rule.factors)
    if asof_ts:
        # 信号按 asof 日（调仓日的上一交易日）收盘重建截面——与回测"月末T出信号、T+1执行"一致
        ref = pd.Timestamp(asof_ts)
        s = spot.copy()
        s["代码"] = s["代码"].astype(str)
        s = s[s["代码"].isin(set(uni["code"]))]
        p0 = pd.to_numeric(s["最新价"], errors="coerce")
        c0 = pd.to_numeric(s["总市值"], errors="coerce")
        shares_map = {cd: float(cv) / float(pv) for cd, pv, cv in zip(s["代码"], p0, c0)
                      if pd.notna(pv) and pv > 0 and pd.notna(cv) and cv > 0}
        mk = _asof_market(s["代码"].tolist(), ref, shares_map, pv_needed)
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
        eps_ttm, ocf_ttm = _ttm_map(codes, rq)
        df["eps_ttm"] = [eps_ttm.get(c) for c in df["代码"]]
        df["cash_quality_ttm"] = [
            (ocf_ttm[c] / eps_ttm[c]) if (eps_ttm.get(c) and eps_ttm[c] > 0 and ocf_ttm.get(c) is not None) else float("nan")
            for c in df["代码"]
        ]
        df["pe_ttm"] = df["price"] / df["eps_ttm"].where(df["eps_ttm"] > 0)
        df["pe"] = df["pe_ttm"]
    else:
        s = spot.copy()
        y = yjbb.copy()
        s["代码"] = s["代码"].astype(str)
        y["股票代码"] = y["股票代码"].astype(str)
        df = s.merge(y, left_on="代码", right_on="股票代码", how="inner")
        df = df[df["代码"].isin(set(uni["code"]))]
        df = df.rename(columns={
            "股票简称": "name", "最新价": "price", "成交额": "amount",
            "总市值": "market_cap", "市盈率-动态": "pe", "市净率": "pb",
            "每股收益": "eps", "每股经营现金流量": "ocf_ps", "所处行业": "industry",
        })
        df["cash_quality"] = df["ocf_ps"] / df["eps"].where(df["eps"] > 0)
        df["pe_ttm"] = df["pe"]  # 实盘快照PE为TTM口径，映射到规范因子名
        codes = set(df["代码"])
        eps_ttm, ocf_ttm = _ttm_map(codes, rq)
        df["cash_quality_ttm"] = [
            (ocf_ttm[c] / eps_ttm[c]) if (eps_ttm.get(c) and eps_ttm[c] > 0 and ocf_ttm.get(c) is not None) else float("nan")
            for c in df["代码"]
        ]
        df["eps_ttm"] = [eps_ttm.get(c) for c in df["代码"]]

        # PE 口径守卫：东财快照 PE 为动态（年化）口径，与研究/腾讯 TTM 口径不一致。
        # 东财来源时用 价格/EPS_TTM 重算，保证 pe_ttm 因子口径恒定（腾讯来源已是 TTM，不动）。
        if "东财" in str(spot_meta.get("source", "")):
            e = pd.Series([eps_ttm.get(c) for c in df["代码"]], index=df.index)
            pe_calc = df["price"] / e.where(e > 0)
            df["pe"] = pe_calc.where(pe_calc.notna(), df["pe"])
            df["pe_ttm"] = df["pe"]

        # 价量因子（小盘规则需要）：从仓库日线计算最新时点值（须先于筛选：require_cols 可能引用价量因子）
        if pv_needed:
            pv = _price_volume(set(df["代码"]), pv_needed)
            df = df.merge(pv, left_on="代码", right_index=True, how="left")

    # 与回测共用的筛选口径（core.filters）：pe_range/pb_max/流动性/市值/护栏/因子完整性
    df = apply_filters(df, rule.filters, rule.factors)

    if base_rule_id:  # 兼容旧实现：先按基础规则的因子完整性过滤
        base = load_rule(base_rule_id)
        df = df.dropna(subset=list(base.factors))

    scored = apply_rule_score(df, rule).dropna(subset=["score"])
    scored = scored.sort_values("score", ascending=False).reset_index(drop=True)
    top = scored.head(n)
    targets = {r["代码"]: 1.0 / n for _, r in top.iterrows()}

    if write and len(top):
        from core.schema import ROOT
        out = top[["代码", "name", "industry", "price", "pe", "pb", "cash_quality", "cash_quality_ttm", "score"]].copy()
        out.columns = ["代码", "名称", "行业", "最新价", "PE", "PB", "现金含量", "现金含量TTM", "综合得分"]
        out.insert(0, "排名", range(1, len(out) + 1))
        out = out.round({"最新价": 2, "PE": 1, "PB": 2, "现金含量": 2, "现金含量TTM": 2, "综合得分": 4})
        p = ROOT / "reports" / f"{pool_id}_{rule_id}_candidates_{datetime.now().strftime('%Y%m%d')}.csv"
        p.parent.mkdir(parents=True, exist_ok=True)
        out.to_csv(p, index=False, encoding="utf-8-sig")
        print(f"[screen:{pool_id}/{rule_id}] 可打分 {len(scored)} -> Top{n}，CSV: {p}", flush=True)
    meta = {"report_q": rq, "spot": spot_meta}
    if asof_ts:
        meta["asof"] = str(asof_ts)
    return {"targets": targets, "top": top, "universe": df, "rule": rule, "meta": meta}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True)
    ap.add_argument("--rule", required=True)
    ap.add_argument("--base-rule", default=None)
    ap.add_argument("--asof", default=None, help="信号数据截止日 YYYY-MM-DD（缺省=最新快照）")
    a = ap.parse_args()
    screen(a.pool, a.rule, a.base_rule, asof_date=a.asof)