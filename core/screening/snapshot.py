"""快照模式截面：用最新全市场快照构造筛选输入。

用途：预览与回归对照（非调仓窗口）。
口径守卫：东财快照 PE 为动态（年化）口径，与研究/腾讯 TTM 口径不一致；
东财来源时用 价格/EPS_TTM 重算，保证 pe_ttm 因子口径恒定（腾讯来源已是 TTM，不动）。
"""
import pandas as pd

from core.screening.factors import price_volume, ttm_map


def build_snapshot_cross_section(spot, yjbb, uni, pv_needed, rq, spot_meta):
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
    eps_ttm, ocf_ttm = ttm_map(codes, rq)
    df["cash_quality_ttm"] = [
        (ocf_ttm[c] / eps_ttm[c]) if (eps_ttm.get(c) and eps_ttm[c] > 0 and ocf_ttm.get(c) is not None) else float("nan")
        for c in df["代码"]
    ]
    df["eps_ttm"] = [eps_ttm.get(c) for c in df["代码"]]

    if "东财" in str(spot_meta.get("source", "")):
        e = pd.Series([eps_ttm.get(c) for c in df["代码"]], index=df.index)
        pe_calc = df["price"] / e.where(e > 0)
        df["pe"] = pe_calc.where(pe_calc.notna(), df["pe"])
        df["pe_ttm"] = df["pe"]

    # 价量因子（须先于筛选：require_cols 可能引用价量因子）
    if pv_needed:
        pv = price_volume(set(df["代码"]), pv_needed)
        df = df.merge(pv, left_on="代码", right_index=True, how="left")
    return df
