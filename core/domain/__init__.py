"""core/domain —— 口径唯一真源。

本层是**纯函数层**：只做横截面/时序口径变换，不做任何 IO。

约束（由 tests/test_architecture_guard.py 强制）：
- 禁止 import core.data / core.config / pipelines / research —— 保持可单测、无副作用
- 研究回测与实盘筛选必须都从这里取口径，杜绝「研究口径 ≠ 生产口径」

模块：
- pit        法定披露截止日、最新报告期、TTM 折算
- valuation  流通市值代理
- limits     涨停判定（含创业板/科创板幅度与 2020-08-24 生效日）
- filters    规则筛选条件与面板列归一
"""
