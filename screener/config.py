"""兼容 shim（M4 归档后）：原 v1 config 已移至 legacy/v1_config.py。

旧 screener 链路（data_layer → screen_v2 → run_v2）仍依赖本模块的
CACHE_DIR / REPORT_DATE；v1 常量从归档文件按需加载，路径始终指向 screener/。
新架构请使用 core/schema.py + config/*.yaml，本文件仅为旧链路兼容保留。
"""
import importlib.util
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
OUTPUT_DIR = BASE_DIR / "output"

# 最新已披露财报期（旧链路常量；新架构用 core.pipeline.latest_report_date() 动态判定）
REPORT_DATE = "20260930"


def _load_v1():
    p = BASE_DIR.parent / "legacy" / "v1_config.py"
    spec = importlib.util.spec_from_file_location("_v1_config", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_v1 = _load_v1()
FACTOR_WEIGHTS = _v1.FACTOR_WEIGHTS
FILTERS = _v1.FILTERS
LOWER_IS_BETTER = _v1.LOWER_IS_BETTER
TOP_N = _v1.TOP_N