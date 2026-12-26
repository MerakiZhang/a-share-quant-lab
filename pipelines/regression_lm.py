"""M2 回归：新通用管道 vs 旧 screener，候选名单/顺序/得分必须一致。

关键设计：两侧都用冻结快照 tests/fixtures/spot_20261218.parquet（12-18 收盘），
与旧基准 CSV（v2_candidates_20261220.csv）同一数据时点——否则快照每日刷新，
回归会随行情漂移而假失败。旧系统的输出重定向到临时目录，不污染真实 reports。
"""
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "screener"))
sys.path.insert(0, str(ROOT / "research"))

from pipelines.screen import screen  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "spot_20261218.parquet"


def main():
    ok = True
    fixture = pd.read_parquet(FIXTURE)
    frozen_meta = {"source": "frozen_fixture(12-18收盘)", "fetched_at": "2026-12-20T11:16:01"}

    # v2 对照（新管道用冻结快照）
    new2 = screen("lm300500", "lm_value_v2", write=False, spot_df=fixture)
    old2 = pd.read_csv(ROOT / "screener/output/v2_candidates_20261220.csv", dtype={"代码": str})
    n_codes = list(new2["top"]["代码"])
    o_codes = list(old2["代码"])
    same_list = n_codes == o_codes
    print(f"[回归v2] 名单+顺序一致: {same_list}")
    if same_list:
        diff = (new2["top"]["score"].values - old2["综合得分"].values)
        print(f"[回归v2] 得分最大偏差: {abs(diff).max():.6f}")
        ok &= abs(diff).max() < 1e-3
    else:
        print("  新:", n_codes[:8], "\n  旧:", o_codes[:8])
        ok = False

    # v3 对照（旧系统同样钉在冻结快照上，输出进临时目录）
    import screen_v2 as old_screen
    import run_v2 as old_run
    old_screen.get_spot = lambda *a, **k: (fixture, frozen_meta)
    with tempfile.TemporaryDirectory() as tmp:
        old_screen.OUTPUT_DIR = Path(tmp)
        old_out = old_screen.run()
    old3 = old_run.build_v3_targets(old_out["universe"])
    # 走生产配置路径（v3 的因子完整性过滤已由 filters.require_cols 显式承担，不再依赖 base_rule）
    new3 = screen("lm300500", "lm_value_v3", write=False, spot_df=fixture)
    same3 = set(new3["targets"]) == set(old3)
    order3 = list(new3["targets"]) == list(old3)
    print(f"[回归v3] 名单一致: {same3} | 顺序一致: {order3}")
    ok &= same3 and order3
    print("\n回归结果:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()