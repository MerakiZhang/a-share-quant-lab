#!/usr/bin/env bash
# 重构闸门：每个阶段结束必须全绿才允许提交。
#   1. 快速单元测试（39 项，含 1 项默认跳过的行为等价测试）
#   2. 行为等价校验（重构前后逐位一致，约 50 秒）
#   3. 冻结快照回归（pipelines/regression_lm.py）
#   4. OpenSpec 规格严格校验
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-/home/meraki/.local/share/venvs/quant/bin/python}"
fail=0

echo "===== 1/4 单元测试 ====="
"$PY" -m unittest discover -s tests 2>&1 | tail -4 || fail=1

echo "===== 2/4 行为等价（QUANT_BASELINE=1）====="
QUANT_BASELINE=1 "$PY" -m unittest tests.test_behavior_equivalence 2>&1 | tail -4 || fail=1

echo "===== 3/4 冻结快照回归 ====="
"$PY" pipelines/regression_lm.py 2>&1 | grep -E "回归结果|名单|顺序" || fail=1

echo "===== 4/4 OpenSpec 严格校验 ====="
openspec validate --specs --strict 2>&1 | tail -2 || fail=1

echo
if [ "$fail" -eq 0 ]; then
  echo "闸门: PASS ✔"
else
  echo "闸门: FAIL ✘（不得提交）"
fi
exit "$fail"
