"""筛选器配置：过滤阈值 + 因子权重。改这里即可调整策略风格。"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
OUTPUT_DIR = BASE_DIR / "output"

# 最新已披露财报期（2026-12 时点应为 2026 三季报）
REPORT_DATE = "20260930"

# ---- 过滤层：先剔除不能碰 / 不值得研究的 ----
FILTERS = {
    "exclude_st": True,        # 剔除 ST / *ST / 退市整理
    "exclude_bj": True,        # 剔除北交所（流动性与门槛差异大）
    "min_amount": 5e7,         # 当日成交额 >= 5000 万（流动性）
    "min_market_cap": 3e9,     # 总市值 >= 30 亿（剔除微盘股）
    "pe_range": (0.0, 60.0),   # 动态 PE：剔除亏损与极端高估值
    "pb_max": 10.0,            # PB 上限
    "min_roe": 5.0,            # 三季报累计 ROE >= 5%（质量底线）
}

# ---- 打分层：横截面百分位排名加权 ----
# 质量 0.35 + 成长 0.30 + 估值 0.35
FACTOR_WEIGHTS = {
    "roe": 0.20,           # 净资产收益率（三季报累计）
    "cash_quality": 0.10,  # 每股经营现金流 / 每股收益（现金含量）
    "gross_margin": 0.05,  # 销售毛利率
    "rev_growth": 0.15,    # 营收同比增速
    "profit_growth": 0.15, # 净利润同比增速
    "pe": 0.20,            # 动态市盈率（越低越好）
    "pb": 0.15,            # 市净率（越低越好）
}
LOWER_IS_BETTER = {"pe", "pb"}

TOP_N = 50