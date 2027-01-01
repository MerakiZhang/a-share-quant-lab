"""快照模式截面：用最新全市场快照构造筛选输入。

用途：预览与回归对照（非调仓窗口）。
口径守卫：东财快照 PE 为动态（年化）口径，与研究/腾讯 TTM 口径不一致；
东财来源时用 价格/EPS_TTM 重算，保证 pe_ttm 因子口径恒定（腾讯来源已是 TTM，不动）。

**已知口径不一致（未改，需决策）**：本模式 market_cap 用快照「总市值」，而 asof 模式
用流通市值代理。stock-screening 规格的市值口径要求作用域是「**asof 信号计算**」，
故快照用总市值不违反规格；但同一 20 亿阈值下两种模式筛掉的股票不同（实测 asof 1704 只
vs snapshot 1848 只），导致非调仓日预览与调仓日实际边界不一致。

统一它属**口径变更**：会让过筛选从 594→592 只、改变百分位排名，并打破
research-pipeline 规格要求的冻结快照回归（旧侧是总市值口径产出的冻结 CSV）。
需走 openspec new change 并同步旧系统 screener/screen_v2.py。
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
