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
| 沪深300+中证500（800只） | 价值v3：现金含量TTM/低PB/低PE，金融股区分 | lm_v3_paper | 2 | 月度 |
| 小盘流动性池（~3000只） | 低换手多因子+双护栏（价格≥3/EPS≥0.05） | sc_v1_paper | 3 | 季度 |

样本外（2023–2026，walk-forward，扣完成本，**与生产筛选口径对齐后**）：
- 大中盘价值 25 只规格约与池等权持平（均值约 -0.7pp/年，2023–2026 累计 +59% vs 等权 +67%）；
  集中到 Top2 则明显跑输（均值约 -16pp/年）——该结论在口径对齐修正后显著弱化，见 `docs/PROGRESS.md` 第十一节
- 小盘低换手 Top3 超额约 +30pp/年（修正基准口径后；含幸存者偏差等乐观因素，需模拟盘持续证伪）
已知边界与实时警报见 `docs/PROGRESS.md` 与各 PREREG 裁决记录。

## 架构

```
core/        引擎层（池/规则无关）：数据仓库·因子·验证·回测·模拟盘·监测
config/      声明式定义：pools/ · rules/ · costs/ · portfolios.yaml
             ★ 加池子/加规则 = 加一个YAML + 预注册文档，core零改动
pipelines/   薄CLI：screen / fetch / update_data / run_daily / regression_lm
data/        统一数据仓库（不入git，脚本重建）：market按代码共享·财报·分红·指数
research/    每规则：PREREG → 验证 → 回测 → 裁决
portfolios/  模拟盘状态与净值（虚拟资金）
docs/        ARCHITECTURE.md · PROGRESS.md · FREQUENCY_PREREG.md
tests/       单元测试（PIT/中性化/成本/涨停/增量更新）
```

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

## 免责声明

本项目为个人量化研究，所有组合均为**虚拟资金模拟盘**。内容基于公开数据，
仅供研究参考，不构成任何投资建议。市场有风险，投资决策请独立判断，
必要时咨询持牌专业机构。