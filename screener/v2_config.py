"""筛选器 v2 配置：阶段2/3 验证通过的修订版。

验证结论（2019-2026，沪深300+中证500）：
  - 有效因子：现金含量(+) / 低PB / 低PE，行业中性化后显著
  - 持有期：季度（3月 IC 0.048 / IR 0.54；6月更强）
  - 样本外 2023-2026：3/4 年跑赢等权，4/4 跑赢沪深300
"""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
RESEARCH_DATA = BASE_DIR.parent / "research" / "data"
OUTPUT_DIR = BASE_DIR / "output"
STATE_FILE = BASE_DIR / "paper_state.json"
NAV_FILE = OUTPUT_DIR / "paper_nav.csv"

# 股票池：与验证一致，限定沪深300+中证500当前成分
POOL_FILE = RESEARCH_DATA / "constituents.parquet"

# 权重方案：revised=完整修订版；conservative=WF保守版（低PE在训练窗从未单独达标）
WEIGHT_PROFILE = "revised"
WEIGHT_PROFILES = {
    "revised": {"cash_quality": (0.40, False), "pb": (0.35, True), "pe": (0.25, True)},
    "conservative": {"cash_quality": (0.60, False), "pb": (0.40, True)},
}

FILTERS = {
    "exclude_st": True,
    "min_amount": 5e7,
    "min_market_cap": 3e9,
    "pe_range": (0.0, 60.0),
    "pb_max": 10.0,
}

TOP_N = 25
REBALANCE_MONTHS = {1, 4, 7, 10}  # 季度末信号 -> 次月首个交易日执行
PAPER_CASH = 1_000_000

# 成本（与回测一致）
SLIPPAGE = 0.001
COMMISSION = 0.00025
MIN_COMMISSION = 5.0
STAMP_TAX_SELL = 0.0005   # 2023-08-28 起
TRANSFER_FEE = 0.00001

# 监测阈值
IC_ROLLING_MONTHS = 24
IC_WARN = 0.02
IR_WARN = 0.3
UNDERPERFORM_QUARTERS_LIMIT = 2  # 连续跑输等权季数 -> 熔断复盘