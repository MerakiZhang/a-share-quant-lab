"""涨跌停口径：涨停判定。

纯函数，无 IO。

Phase 2 收敛前有两套实现且规则已经不一致：
- core/pipeline.limit_up_closed（回测）：创业板 2020-08-24 前 10%、后 20%
- core/portfolio.limit_up_codes（模拟盘）：创业板/科创板一律 20%

统一为 limit_pct(code, date)：date 缺省表示「现行规则」（等价模拟盘口径），
给定 date 则按当日生效规则（等价回测口径）。两套调用方均保持原行为。
"""
import pandas as pd

# 创业板涨跌幅由 10% 放宽到 20% 的生效日
CHINEXT_20PCT_FROM = pd.Timestamp("2020-08-24")
# 判定容差：抵消 round 到分位产生的边界误差
TICK_EPS = 0.001


def limit_pct(code, date=None, name=None):
    """该代码在 date 的涨停幅度。date=None 表示现行规则。

    name 传入股票简称时识别 ST（5%）；北交所（4/8/92 前缀）为 30%。
    2027-01-01 审计补齐：旧实现只有 68/30/其它三档，导致北交所涨 10% 就被误判
    涨停而剔除买入、ST 真实 5% 涨停判不出（会去买入实际买不到的股票）。
    """
    if name and "ST" in str(name).upper():
        return 0.05                       # ST / *ST
    if code.startswith("68"):             # 科创板：始终 20%
        return 0.20
    if code.startswith("30"):             # 创业板：2020-08-24 起 20%
        if date is None:
            return 0.20
        return 0.20 if pd.Timestamp(date) >= CHINEXT_20PCT_FROM else 0.10
    if code.startswith(("4", "8", "92")):  # 北交所：30%
        return 0.30
    return 0.10


def is_limit_up(price, prev_close, code, date=None, name=None):
    """price 相对 prev_close 是否封涨停。

    prev_close 必须是**执行日之前**最后一根未复权收盘价——若取到执行日当天收盘，
    涨停股将永远判不出来（2026-12-21 审计修复项）。
    """
    if prev_close is None:
        return False
    try:
        if pd.isna(prev_close):
            return False
    except (TypeError, ValueError):
        pass
    prev_close = float(prev_close)
    if prev_close <= 0:
        return False
    if price is None:
        return False
    try:
        if pd.isna(price):
            return False
    except (TypeError, ValueError):
        pass
    pct = limit_pct(code, date, name)
    return float(price) >= round(prev_close * (1 + pct), 2) - TICK_EPS


def limit_up_closed(code, date, raw_close, name=None):
    """回测口径：从收盘序列 raw_close（{code: Series}）取 date 及之前最近一根判定。

    时点守卫：取不到、距 date 超过 10 天（长期停牌）或没有前一根时，一律判为非涨停。
    """
    s = raw_close.get(code)
    if s is None:
        return False
    i = s.index.searchsorted(date, side="right") - 1
    if i < 1 or (date - s.index[i]).days > 10:
        return False
    return is_limit_up(float(s.iloc[i]), float(s.iloc[i - 1]), code, date, name)
