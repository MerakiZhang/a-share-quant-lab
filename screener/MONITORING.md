# 监测与熔断规则（现行通用架构版，2026-12-26 重写）

> 旧版（screener/run_v2.py、paper_state.json、双规格并行）已随新架构迁移废弃。
> 现行入口：`pipelines/update_data.py`（数据） + `pipelines/run_daily.py`（编排）。

## 运行节奏
- **数据更新**：每周跑 `python pipelines/update_data.py --workers 5`
  （指数/快照/分红/交易日历 → 新鲜度检查 → 日线增量续尾 → hfq_tax 重建）
- **日常运行**：`python pipelines/run_daily.py`（筛选→窗口内调仓→净值→监测）
  - 启动自动刷新 000300 指数与前瞻交易日历缓存，保证"首个交易日当天"窗口可判定
  - 强制刷新行情快照（不复用 12h 缓存）；调仓日建议 **15:00 收盘后**运行
  - 非交易日回退到最近交易日记录净值（净值日期不写周末/节假日）
- **调仓窗口**：`lm_v3_paper` 每月首个交易日；`sc_v1_paper` 每季度（1/4/7/10 月）首个交易日；
  代码强制校验，**错过不补**。日历未覆盖本月时明确报"无法判定窗口"（不再静默等待）

## 模拟盘执行口径（`core/portfolio.py`）
- **差额调仓**：按目标权重算目标股数，只交易与现有持仓的差额（与回测引擎 rebalance_weights 同口径），
  同一目标重复调仓 0 交易、0 成本
- **涨停剔除**：执行日收盘封涨停的股票从目标中剔除（基准=执行日之前收盘，含 20% 板规则）
- **分红入账**：除息日之前已持有（holdings_since < ex_date）享派息，按 10% 红利税扣减入现金
  （与 hfq_tax 税务行情口径一致；未区分持股期 20%/10%/0%）
- **成本**：佣金万2.5（最低5元）、印花税卖出0.05%、过户费0.001%、滑点（standard 0.1% / smallcap 0.3%）、T+1、100股整手

## 因子衰减监测（`core/monitor.py: rolling_ic`）
- 口径：最近 24 个月、**不重叠季末采样（3/6/9/12 月）**、3 月持有期、行业中性化 Rank IC
- 阈值：|IC| ≥ 0.02 且 对齐 IR ≥ 0.3
- 状态与动作：
  - `ok`：健康
  - `warn_decay`：未达阈值 → 降权或剔除该因子，复核组合逻辑
  - `negative`（仅核心因子 `cash_quality*`）：对齐 IC 转负（均值 < 0）→ **停用该因子并全面复盘**
    （监测只告警、不自动改权重；规则权重变更须重过 walk-forward 后人工落地）

## 熔断（`core/monitor.py: circuit_breaker`）
- 基准：股票池等权（季度再平衡、含分红 hfq、无成本）
- **连续 2 个季度跑输等权 → TRIGGERED_review**：`run_daily` 自动**暂停本次调仓**（仅记净值与监测），
  强制复盘（风格环境？因子失效？数据问题？）；人工确认后方可恢复，恢复后重新计数

## 当前状态（2026-12-26 审核修复后重算）
- `lm_v3_paper`：**cash_quality_ttm 对齐 IC 转负**（IC -0.0073 / 对齐 IR -0.258）→ `negative`
  触发"核心因子转负"告警（monitor action 提示停用复盘）；PB（0.41）、PE_TTM（0.48）健康
- `sc_v1_paper`：cash_quality_ttm `warn_decay`（IC +0.0117 / IR 0.417）；低换手/低波/反转/PB/小市值健康
- ⚠️ 两项告警均**未自动改权重**——是否对 `lm_value_v3` 的现金含量（40%）停用/降权，需人工决策并重过 WF

## 文件
- `portfolios/<id>/state.json`：现金/持仓/交易/净值/分红（虚拟资金）
- `portfolios/<id>/nav.csv`：逐日净值（交易日日期）
- `portfolios/<id>/monitoring.json`：最近一次监测结果（含 core_negative 与 action）
- `reports/<pool>_<rule>_candidates_<date>.csv`：候选名单
