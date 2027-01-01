"""估值口径：流通市值代理。

纯函数，无 IO。

统一口径（研究面板与实盘筛选必须同公式，否则同一只股票两边可打分性不一致）：
    流通市值代理 = 未复权收盘价 ×（成交量 ÷ 换手率）
其中换手率为百分数（2.0 表示 2%），成交量为股数。

Phase 2 收敛前该公式在三处各写一遍（core/pipeline.build_panel、
pipelines/screen._price_volume、pipelines/screen._asof_market），
任一处改动都会静默造成研究与生产边界不一致。
"""
import pandas as pd


def float_market_cap(price, volume, turnover_pct):
    """流通市值代理；成交量或换手率缺失/非正时返回 NaN（不猜测、不回退）。

    注意：不对 price 做正性校验——调用方对 price<=0 的处理各不相同
    （面板构建直接跳过该行，筛选侧保留 0 值），此处保持中性以免改变既有行为。
    """
    for v in (volume, turnover_pct):
        if v is None:
            return float("nan")
        try:
            if pd.isna(v):
                return float("nan")
        except (TypeError, ValueError):
            pass
    volume, turnover_pct = float(volume), float(turnover_pct)
    if volume <= 0 or turnover_pct <= 0:
        return float("nan")
    return float(price) * (volume / (turnover_pct / 100.0))
