"""通用实盘筛选：screen(pool, rule) → 候选池 + 目标权重。

规则差异全部来自 RuleDef；base_rule_id 仅用于 lm_v3 对旧实现的兼容回归。
"""
from datetime import date, datetime

import pandas as pd

from core import data as D
from core.factors import apply_rule_score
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
        close = h.set_index("date")["close"].sort_index()
        to = r.set_index("日期")["换手率"].sort_index()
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
            v = float(h.set_index("date")["volume"].sort_index().iloc[-1])
            raw_close = float(r.set_index("日期")["收盘"].sort_index().iloc[-1])
            row["size"] = raw_close * (v / (t / 100)) if t > 0 and v > 0 else float("nan")
        rows[c] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def screen(pool_id, rule_id, base_rule_id=None, write=True, spot_df=None, top_n=None):
    """spot_df: 可选冻结快照（回归测试用）；top_n: 组合级持仓数覆盖（缺省用规则值）。"""
    rule = load_rule(rule_id)
    n = top_n or rule.top_n
    if spot_df is not None:
        spot, spot_meta = spot_df, {"source": "frozen_fixture", "fetched_at": "fixture"}
    else:
        spot, spot_meta = D.get_spot()
    rq = latest_report_date()
    yjbb = D.get_yjbb(rq)
    uni = resolve(pool_id, save=write)  # 只读调用（write=False）不落盘池快照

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

    f = rule.filters
    if f.get("exclude_st", True):
        df = df[~df["name"].str.contains("ST|退", na=False)]
    df = df[df["price"].notna() & (df["amount"] >= f.get("min_amount", 0))]
    df = df[df["market_cap"] >= f.get("min_market_cap", 0)]
    if "pe_range" in f:
        lo, hi = f["pe_range"]
        df = df[df["pe"].notna() & (df["pe"] > lo) & (df["pe"] <= hi)]
    if "pb_max" in f:
        df = df[df["pb"].notna() & (df["pb"] > 0) & (df["pb"] <= f["pb_max"])]
    elif "pb" in rule.factors:
        df = df[df["pb"].notna() & (df["pb"] > 0)]
    if "min_price" in f:  # 价格缓冲（防面值退市线贴近股）
        df = df[df["price"] >= f["min_price"]]
    if "min_eps_ttm" in f:  # 质量底线（挡近零EPS导致的现金含量比值假象）
        df = df[df["eps_ttm"].notna() & (df["eps_ttm"] >= f["min_eps_ttm"])]
    if f.get("require_cols"):  # 因子完整性过滤（取代旧 base_rule 的隐式依赖）
        df = df.dropna(subset=list(f["require_cols"]))

    # 价量因子（小盘规则需要）：从仓库日线计算最新时点值
    pv_needed = {"turnover_20d", "reversal_20d", "vol_60d", "size"} & set(rule.factors)
    if pv_needed:
        pv = _price_volume(set(df["代码"]), pv_needed)
        df = df.merge(pv, left_on="代码", right_index=True, how="left")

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
    return {"targets": targets, "top": top, "universe": df, "rule": rule,
            "meta": {"report_q": rq, "spot": spot_meta}}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True)
    ap.add_argument("--rule", required=True)
    ap.add_argument("--base-rule", default=None)
    a = ap.parse_args()
    screen(a.pool, a.rule, a.base_rule)