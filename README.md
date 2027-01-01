# a-share-quant-lab

A股量化研究框架：**多池 × 多规则**因子选股，预注册纪律 + walk-forward 样本外验证 + 模拟盘跟踪。

> 研究项目，非投资建议。历史表现不预示未来收益。

## 这个项目在做什么

用可复现的流程研究A股选股规则，每条规则必须通过样本外检验才能进入模拟盘：

```
建池 → 预注册假设 → 因子验证(IC/IR) → walk-forward回测(含完整成本)
     → 压力检验(股灾段/流动性) → 裁决(validated/rejected) → 模拟盘 → 监测熔断
```

核心原则：
- **预注册**：假设与门槛在检验前落盘（`research/*/PREREG.md`），防数据挖掘
- **成本诚实**：佣金/印花税/过户费/滑点/红利税/成交量参与约束全部建模
- **否决也是产出**：短线波段策略经检验"信号真实但毛边际付不起往返成本"，被成本关否决存档（`research/swing/`）
- **规格敏感如实报告**：同一因子不同口径样本外差异显著，用双规格并行让未来数据裁决

## 当前状态

| 池子 | 规则 | 模拟盘 | 持仓 | 调仓 |
|---|---|---|---|---|
| 沪深300+中证500（800只） | 非流动性+低成交额（候选 lm_liq_v1） | lm_liq_paper | 5 | 季度 |
| 小盘流动性池（~3000只） | 低换手多因子+双护栏（价格≥3/EPS≥0.05） | sc_v1_paper | 5 | 季度 |
| （已停用）沪深300+中证500 | 价值v3（无样本外超额） | lm_v3_paper | — | — |

当前配置：两池各 5 只、季度调仓（2026-12-26 网格分析后决策，见 `research/grid5/REPORT.md`）。

样本外（2023–2026，walk-forward，扣完成本）：
- 大中盘：价值v3 在生产筛选口径下 25 只无超额（约 -0.7pp/年），两轮重研（30因子库）未找到可上线规则；
  探索性候选 `lm_liq_v1`（非流动性+低成交额）Top25 +4.8pp/年、Top5 季度 +13.2pp/年（2/4 年胜，波动大）
- 小盘低换手（3037只面板、口径对齐后）：Top30 +12.5pp/年、Top10 +25.1pp、Top5 季度 +29.0pp（均 4/4 年胜，回撤放大至 -33.6%）
- `research/grid5/REPORT.md`：两池各自 5 只 × 季度/月度 × 持仓数网格分析（探索性，非预注册）
已知边界与实时警报见 `docs/PROGRESS.md` 与各 PREREG 裁决记录。

## 架构

```
core/        引擎层（池/规则无关），分层且依赖只向下：
             domain（口径唯一真源·纯函数）· data（仓库与数据源）· config（路径注入）
             screening（筛选）· paper（模拟盘）· pipeline（面板/验证/回测）
             universe（池解析）· monitor（监测熔断）· factors · factor_library · schema
config/      声明式定义：pools/ · rules/ · costs/ · portfolios.yaml
             ★ 加池子/加规则 = 加一个YAML + 预注册文档，core零改动
pipelines/   薄CLI：screen / fetch / update_data / run_daily / regression_lm
data/        统一数据仓库（不入git，脚本重建）：market按代码共享·财报·分红·指数
research/    每规则：PREREG → 验证 → 回测 → 裁决（依赖 core，不得反向）
portfolios/  模拟盘状态与净值（虚拟资金）
docs/        ARCHITECTURE.md · PROGRESS.md · FREQUENCY_PREREG.md
openspec/    工程规格（基线 specs/ + 变更 changes/，见「工程变更流程」）
tests/       单元测试 · 架构守护 · 未定义名检查 · 行为基线 · 回归
```

分层约束由测试强制（`tests/test_architecture_guard.py`）：`core` 不得 import `pipelines`/`research`；
`core/domain` 不得依赖 `data`/`config` 且不得做文件 IO。口径（PIT/TTM、流通市值代理、涨停、筛选条件）
统一收口在 `core/domain`，研究与生产共用同一份——历史上这些口径各有 2~3 份副本，是最危险的隐性耦合。

改动提交前须过四道闸门：`bash tests/gate.sh`（单元测试 / 行为等价基线 / 冻结快照回归 / OpenSpec strict）。

## 快速开始

```bash
# Python 3.14 虚拟环境
python -m venv ~/.local/share/venvs/quant
~/.local/share/venvs/quant/bin/pip install -r requirements.txt

# 重建数据（akshare免费源，全量约数小时；日常增量更新约半小时）
python pipelines/fetch.py --pool lm300500 --tax
python pipelines/update_data.py --workers 5     # 检查新鲜度+增量续尾

# 日常运行：筛选→窗口内调仓→净值→监测（自动刷新交易日历与快照；熔断自动暂停调仓）
python pipelines/run_daily.py

# 年度权重重选建议稿（不改配置，人工审核后采纳）
python pipelines/reweight.py --rule sc_lowturn_v1

# 测试与回归
python -m unittest discover -s tests
python pipelines/regression_lm.py
```

行情数据不入仓库（体积与版权考虑），由 akshare 脚本重建；财务/分红/指数同样本地缓存。

## 工程变更流程（OpenSpec）

工程需求（加池子/加规则/改交易纪律/改数据口径等）走 OpenSpec 规格驱动流程：
`openspec new change <name>` 写 proposal → specs → tasks → 实施 → `openspec archive`；系统现状的基线规格在 `openspec/specs/`（7 个能力，可用 `openspec list --specs` 查看、`openspec validate --specs --strict` 校验）。
研究假设的验证与裁决仍走 `research/*/PREREG.md`（预注册纪律），不进 OpenSpec。

## 免责声明

本项目为个人量化研究，所有组合均为**虚拟资金模拟盘**。内容基于公开数据，
仅供研究参考，不构成任何投资建议。市场有风险，投资决策请独立判断，
必要时咨询持牌专业机构。