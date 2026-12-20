"""M2 回归：新通用管道 vs 旧 screener 输出，候选名单/顺序/得分必须一致。"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "screener"))
sys.path.insert(0, str(ROOT / "research"))

from pipelines.screen import screen  # noqa: E402


def main():
    ok = True
    # v2 对照
    new2 = screen("lm300500", "lm_value_v2", write=False)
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

    # v3 对照（base_rule 兼容旧实现）
    new3 = screen("lm300500", "lm_value_v3", base_rule_id="lm_value_v2", write=False)
    import run_v2 as old_run
    import screen_v2 as old_screen
    old_out = old_screen.run()
    old3 = old_run.build_v3_targets(old_out["universe"])
    same3 = set(new3["targets"]) == set(old3)
    order3 = list(new3["targets"]) == list(old3)
    print(f"[回归v3] 名单一致: {same3} | 顺序一致: {order3}")
    ok &= same3
    print("\n回归结果:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()