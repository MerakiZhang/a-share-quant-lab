# 项目架构（多池 × 多规则通用框架）

## 三层正交概念
- **池子 Pool**（`config/pools/*.yaml`）：哪些股票。成员规则 + 刷新频率
- **规则 Rule**（`config/rules/*.yaml`）：怎么选股。因子权重/方向/中性化/金融股处理/调仓周期/成本/基准/生命周期状态
- **组合 Portfolio**（`config/portfolios.yaml`）：池 × 规则 × 资金 × 起始日的实例，模拟盘与监测的单位

多对多自由组合：同一规则可跨池复用，同一池可挂多规则对决。

## 分层与依赖方向

依赖**只允许自上而下**；下层不得反向 import 上层。该约束由 `tests/test_architecture_guard.py`
用 AST 静态扫描强制，违反即测试失败。

```
pipelines/          薄 CLI：只做参数解析与编排调用，不含任何口径
   ↓
core/ 业务模块      screening（筛选）· paper（模拟盘）· pipeline（面板/验证/回测）
                    universe（池解析）· monitor（监测熔断）· factor_library（扩展因子库）
   ↓
core/domain         口径唯一真源——纯函数、无 IO、可单测
                    pit（PIT/TTM）· valuation（流通市值代理）· limits（涨停）· filters（筛选条件）
   ↓
core/data · core/config   仓库与数据源 / 路径与配置
```

两条硬约束：
- `core/**` 不得 import `pipelines` / `research`
- `core/domain/**` 不得 import data/schema/config，也不得做文件 IO（保持纯函数）

## 目录
```
core/
  config/     paths（可注入路径集合，测试用 paths.override 隔离 IO）
  data/       store（布局+只读检查）· sources（唯一 akshare 入口）· calendar · updater（续尾+并发）
  domain/     口径唯一真源（纯函数）：pit · valuation · limits · filters
  universe/   池解析（config/pools → 当日清单 + 按日快照）
  screening/  factors · snapshot（快照截面）· asof（T-1 截面）· screen（编排）
  pipeline/   panel（PIT 面板）· validation（IC/选权）· backtest（akquant 适配收敛于此）
  paper/      state · window（调仓纪律）· dividends · broker（撮合+成本）· valuation
  schema.py   配置 dataclass 与严格校验      factors.py  中性化与规则打分
  monitor.py  滚动 IC + 池等权熔断           factor_library.py  扩展因子库
config/      声明式配置（扩展只改这里）：pools / rules / costs / portfolios.yaml
pipelines/   薄CLI：screen / fetch / update_data / build_tax_bars / migrate_data /
             regression_lm / run_daily / reweight / rebuild_panel
data/        统一仓库（gitignore）：market/{code}/{raw,hfq,hfq_tax} · fundamentals · index ·
             calendar(交易日历) · universe/{pool}/{date} · panels/{pool} · spot
research/    研究产物：{rule或pool}/PREREG.md + 验证/回测脚本与结果（依赖 core，不得反向）
portfolios/  组合状态与净值（state.json gitignore）
reports/     候选池CSV/报告
screener/    旧生产系统（M2回归通过后保留备用，入口已被 pipelines/run_daily.py 取代）
legacy/      v1 已证伪脚本归档
tests/       单元测试 + 架构守护 + 未定义名检查 + 行为基线 + 回归
```

## 扩展工作流
**加池子**：`config/pools/新yaml` → `python pipelines/fetch.py --pool 新池 --tax`（增量拉数）→ `python pipelines/rebuild_panel.py --pool 新池`（建面板+扩展因子列）
**加规则**：先写 `research/{rule}/PREREG.md`（假设先于检验）→ `config/rules/新yaml`（status: proposed）→ 验证/WF/回测 → 达标改 validated → `portfolios.yaml` 加组合行
**日常运行**：`python pipelines/run_daily.py`（全部组合：筛选→窗口内调仓→净值→监测；启动自动刷新交易日历与行情快照；熔断触发时自动暂停调仓；**调仓信号用 T-1 收盘数据**，非窗口预览用最新收盘）

**年度权重重选（协议化）**：`python pipelines/reweight.py --rule <rule_id>` → 出建议稿 `reports/reweight_*.json`，不自动改配置（采纳须人工审核+回归）

**数据更新**：`python pipelines/update_data.py --workers 5`（检查新鲜度→指数/快照/分红刷新→日线增量续尾到最新交易日→税务行情重建→池快照存档）；`--check-only` 只检查不下载。续尾带重叠校验：复权基准漂移或长期停牌无重叠时自动全量重拉，防拼接错误。

## 关键机制
1. **因子规范名**：pe_ttm（实盘快照PE映射）、cash_quality/cash_quality_ttm 等，见 core/factors.py FACTOR_META
2. **增量数据调度**：只拉仓库缺失的 (code, kind)，断点续传；财报/分红全市场共享零重复
3. **PIT**：法定披露截止日（Q1/年报→5-1，中报→9-1，三季报→11-1），同日多期取最新
4. **预注册纪律**：PREREG 先于检验；status 生命周期防止被否决规则复活；不按样本内表现挑规格
5. **可复现**：结果带配置哈希；universe 按日快照；git 分步提交
6. **回归安全网**：pipelines/regression_lm.py 保证架构重构不改变已验证数字
7. **口径唯一真源**：`core/domain/` 收口 PIT/TTM、流通市值代理、涨停判定、筛选条件四组口径，
   研究回测与实盘筛选都只从它取，杜绝"验证口径≠生产口径"。历史上这四组口径各有 2~3 份副本，
   改一处另几处静默偏离——收敛后由 `tests/test_domain.py` 的「历史公式锁定测试」防回退
8. **信号时点**：调仓日信号取 T-1 收盘（screen asof_date），非窗口预览取最新交易日收盘
9. **路径注入**：`core/config/paths.py` 的 `paths.override(...)` 取代改模块全局常量，
   测试隔离 IO 不再依赖执行顺序
10. **架构守护**：`tests/test_architecture_guard.py` 用 AST 扫描强制分层约束；
    `tests/test_undefined_names.py` 拦截"漏导入"（函数体内的 NameError 导入检查查不出）

## 重构闸门
`bash tests/gate.sh` —— 四道闸门全绿才允许提交：
1. 单元测试（`python -m unittest discover -s tests`）
2. **行为等价**：`QUANT_BASELINE=1 python -m unittest tests.test_behavior_equivalence`
   对照 `tests/fixtures/behavior_baseline.json` 逐位比对 screen/面板/build_panel/研究/监测/组合状态/纯口径函数；
   输入指纹漂移时**显式报"输入漂移"**（退出码 3）而非误判成行为回归
3. 冻结快照回归 `pipelines/regression_lm.py`
4. OpenSpec 严格校验 `openspec validate --specs --strict`

基线只应在「确认当前行为正确」时用 `python tests/baseline.py --write` 重写；
重构过程中不得重写，否则等于把改动洗白。

## 当前轨道（2026-12-26 起：两池各 5 只 · 季度）
| 池 | 规则 | 状态 | 组合（各100万，2027-01-04首调） |
|---|---|---|---|
| lm300500（800只） | lm_liq_v1：非流动性+低成交额（候选，非严格预注册） | candidate | lm_liq_paper（5只·季度） |
| sc_liq（约2900~3000只，流动性边界日间波动） | sc_lowturn_v1：6因子+双护栏（价格≥3/EPS≥0.05） | paper | sc_v1_paper（5只·季度） |
| lm300500 | lm_value_v3 | retired | 已停用（口径对齐后无样本外超额） |
| lm300500 | lm_value_v2 | retired | 已归档（与v3头部重合） |

## 工程变更流程（OpenSpec）
- 系统现状的基线规格：`openspec/specs/<capability>/spec.md`（data-warehouse / universe-resolution / stock-screening /
  paper-portfolio / monitoring / config-system / research-pipeline）；校验：`openspec validate --specs --strict`
- 新工程需求：`openspec new change <name>` → proposal/design/tasks → 实施 → `openspec archive` 合并进主规格
- 边界：OpenSpec 管工程行为与约束；因子有效性/预注册/裁决仍归 `research/*/PREREG.md` 与 `docs/PROGRESS.md`
- 改筛选/回测/交易纪律口径时须同步更新对应 spec，并保证 `bash tests/gate.sh` 四道闸门全绿

> 注：2027-01-01 的六阶段重构属**实现重构、行为不变**（口径数值、交易纪律、数据口径均未改），
> 故未改动任何 OpenSpec 规格；仅更新了本文件的分层与目录说明。

## 运行环境
venv：`~/.local/share/venvs/quant/bin/python`（Python 3.14，依赖见 requirements.txt）