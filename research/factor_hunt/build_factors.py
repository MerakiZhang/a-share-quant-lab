"""因子库构建（研究侧薄壳）：实现已收敛到 `core/factor_library.py`。

依赖方向：research → core（原先是 pipelines → research，属分层倒置，已在 Phase 1 修正）。

输入：data/panels/{pool}/panel.parquet + data/market/{code}/{raw,hfq}.parquet + fundamentals
输出：research/factor_hunt/{pool}_factors.parquet
  columns: 基础面板列 + 新因子列 + pass_base（该池生产筛选口径标记）

因子清单与口径说明见 core/factor_library.py 与 research/factor_hunt/PREREG.md。

用法：
  python research/factor_hunt/build_factors.py            # 两池全量
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.factor_library import compute_extended_factors  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent
POOLS = {"lm300500": "lm_value_v3", "sc_liq": "sc_lowturn_v1"}


def build(pool, rule_id):
    """构建扩展因子面板并写出 research/factor_hunt/{pool}_factors.parquet。"""
    return compute_extended_factors(pool, rule_id, out_path=OUT_DIR / f"{pool}_factors.parquet")


if __name__ == "__main__":
    for pool, rule in POOLS.items():
        build(pool, rule)
