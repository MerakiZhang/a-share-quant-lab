"""通用因子层：中性化 / 金融股处理 / 规则驱动的综合打分。

因子本身是面板列（研究）或快照派生列（实盘），本模块只做横截面变换与合成，
规则（RuleDef）决定用哪些因子、权重、方向、中性化与金融股处理。
"""
import numpy as np
import pandas as pd

FIN_PATTERN = "银行|证券|保险"

# 因子元数据：默认方向（lower_better）与口径说明
FACTOR_META = {
    "cash_quality": {"lower_better": False, "desc": "累计OCF/EPS"},
    "cash_quality_ttm": {"lower_better": False, "desc": "TTM OCF/EPS"},
    "pb": {"lower_better": True, "desc": "市净率"},
    "pe": {"lower_better": True, "desc": "市盈率(实盘快照TTM)"},
    "pe_ttm": {"lower_better": True, "desc": "自算TTM市盈率"},
    "roe": {"lower_better": False, "desc": "累计ROE"},
    "rev_growth": {"lower_better": False, "desc": "营收同比"},
    "profit_growth": {"lower_better": False, "desc": "净利同比"},
    "gross_margin": {"lower_better": False, "desc": "毛利率"},
    "reversal_20d": {"lower_better": True, "desc": "20日收益(反转)"},
    "turnover_20d": {"lower_better": True, "desc": "20日均换手(低换手溢价)"},
    "vol_60d": {"lower_better": True, "desc": "60日波动率(低波动)"},
    "size": {"lower_better": True, "desc": "总市值(池内小市值)"},
    "momentum_12_1": {"lower_better": False, "desc": "12-1月动量"},
}


def fin_mask(industry):
    return industry.fillna("").str.contains(FIN_PATTERN)


def neutral_rank(cs, col, method="plain", shrink_k=5):
    x = cs[col].rank(pct=True)
    ind = cs["industry"].fillna("未知")
    if method == "plain":
        return x - x.groupby(ind).transform("mean")
    if method == "shrink":
        g = x.groupby(ind)
        n = g.transform("count")
        mean = g.transform("mean")
        lam = n / (n + shrink_k)
        return x - lam * (mean - x.mean())
    if method == "none":
        return x - x.mean()
    raise ValueError(f"未知中性化方法 {method}")


def composite(cs, factors, lower_better, financials="none", industry_method="plain", size_neutral=False):
    """规则驱动综合得分。factors: {名: 权重}。返回与 cs 同索引的 Series（缺失为 NaN）。
    size_neutral=True 时追加市值五分位序贯去均值（size 因子自身除外，避免自我抵消）。"""
    scores = pd.Series(0.0, index=cs.index)
    wsum = pd.Series(0.0, index=cs.index)
    total_w = sum(factors.values())
    fin = fin_mask(cs["industry"]) if "industry" in cs else pd.Series(False, index=cs.index)
    sq = None
    if size_neutral and "size" in cs and cs["size"].notna().sum() >= 30:
        sq = pd.qcut(cs["size"].rank(method="first"), 5, labels=False)
    for f, w in factors.items():
        x = neutral_rank(cs, f, industry_method)
        if sq is not None and f != "size":
            x = x - x.groupby(sq).transform("mean")
        contrib = w * (-x if f in lower_better else x)
        if f.startswith("cash_quality") and financials == "renorm":
            contrib = contrib.where(~fin, 0.0)
            wsum += pd.Series(w, index=cs.index).where(~fin, 0.0)
        else:
            wsum += w
        scores += contrib
    if financials == "renorm":
        scores = scores / wsum.replace(0, np.nan) * total_w
    return scores


def apply_rule_score(cs, rule):
    """按 RuleDef 打分；financials=exclude 时先剔除金融股；
    financials=renorm 时金融股只要求非现金类因子完整（现金含量对金融股不适用，缺失不应剔除该股）。"""
    need = list(rule.factors)
    if rule.financials == "renorm" and "industry" in cs:
        fin = fin_mask(cs["industry"])
        noncash = [f for f in need if not f.startswith("cash_quality")]
        bad = (fin & cs[noncash].isna().any(axis=1)) | (~fin & cs[need].isna().any(axis=1))
        d = cs[~bad].copy()
    else:
        d = cs.dropna(subset=need).copy()
    if rule.financials == "exclude":
        d = d[~fin_mask(d["industry"])]
    if d.empty:
        return d.assign(score=pd.Series(dtype=float))
    method = rule.neutralize.get("industry", "plain")
    size_neutral = rule.neutralize.get("size_quintile", False)
    return d.assign(score=composite(d, rule.factors, rule.lower_better, rule.financials, method, size_neutral))