"""行为等价测试：重构前后输出必须逐位一致。

默认跳过（捕获约 50 秒，含 25 万行面板哈希与 WF 选权）。
作为重构闸门时显式开启：

    QUANT_BASELINE=1 python -m unittest tests.test_behavior_equivalence -v

基线文件 tests/fixtures/behavior_baseline.json 由 `python tests/baseline.py --write` 生成，
只应在「确认当前行为正确」时重写，重构过程中不得重写。
"""
import os
import unittest

RUN = os.environ.get("QUANT_BASELINE") == "1"


@unittest.skipUnless(RUN, "设置 QUANT_BASELINE=1 以运行行为等价校验（约 50 秒）")
class TestBehaviorEquivalence(unittest.TestCase):
    def test_capture_matches_frozen_baseline(self):
        import json

        from tests import baseline

        self.assertTrue(baseline.BASELINE.exists(),
                        f"缺少基线 {baseline.BASELINE}，先运行 python tests/baseline.py --write")
        frozen = json.loads(baseline.BASELINE.read_text(encoding="utf-8"))
        current = baseline.capture()

        # 输入漂移 ≠ 重构回归：必须显式区分，否则数据一刷新就产生假 FAIL
        drift = baseline.diff(frozen.get("inputs", {}), current.get("inputs", {}), "inputs")
        if drift:
            self.fail("输入数据已漂移，基线不可比（不是重构回归）。"
                      "确认新输入下行为正确后运行 python tests/baseline.py --write 重新冻结。\n  "
                      + "\n  ".join(drift[:30]))

        diffs = baseline.diff({k: v for k, v in frozen.items() if k != "inputs"},
                              {k: v for k, v in current.items() if k != "inputs"})
        self.assertEqual(diffs, [], "行为与基线不一致：\n  " + "\n  ".join(diffs[:40]))


if __name__ == "__main__":
    unittest.main()
