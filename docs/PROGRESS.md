# 项目进度交接记录（暂停点）

**记录时间：2026-12-20 16:20，16:45 更新终态 ｜ 状态：✅ 已恢复并完成（20:50）——sc_liq 裁决 validated，三组合模拟盘就绪，本交接清单全部执行完毕**

## 〇、全面体检记录（2026-12-21 22:50）

**发现并修复 6 项错误/隐患**（17 项测试全绿 + 冻结快照回归 PASS + run_daily 三组合端到端通过）：
1. **旧 screener 链路断裂**（M4 归档 config.py 时引入）：新建 `screener/config.py` 兼容 shim，
   legacy/v1_run_screener 导入修正。旧链路恢复可运行
2. **回归测试设计缺陷**：原对照"实时新管道 vs 冻结旧 CSV"，快照每日刷新导致隔天必假失败。
   改为两侧同用冻结快照 `tests/fixtures/spot_20261218.parquet`，旧系统输出重定向临时目录
3. **requirements.txt 格式损坏**：`xlrd==2.0.2pyyaml==6.0.5` 粘连 → 已分行
4. **涨停判定基准日隐患**：raw 若含执行日当天数据，iloc[-1] 取到当日收盘 → 涨停股永远判不出。
   改为严格取执行日之前最后一根收盘（core/portfolio.limit_up_codes，附单元测试）
5. **停牌估值计 0**：mark_to_market 快照缺价时计 0 → 改为沿用最近 raw 收盘兜底
6. **上市日期接口抖动防漂移**：_listing_dates 加 30 天缓存 + 失败回退过期缓存
   （12-20 池漂移 3073→3137 的根因修复）；另加东财快照 PE 动态口径守卫（自动改算 TTM）

**核验通过项**：11,811 个行情文件零异常（列/空文件/日期排序/重复全查）；三组合状态干净
（各 100 万现金空仓）；指数文件齐全；池日间变动（3073→3153）纯属流动性边界波动，次新漏网 0。

**遗留备忘（不擅自改，需再验证才动）**：
- FIN_PATTERN 未含"多元金融"（渤海租赁/中油资本仍用现金含量因子）——改它=改已验证规则，须重过 WF
- 模拟盘 NAV 不计分红现金 —— ✅ 2026-12-26 已修复（credit_dividends：除息入账、10%税）
- 监测熔断的等权基准用 hfq（含税前口径）—— 2026-12-26 已改季度再平衡等权（hfq 含税前后差异微小）
- 中证2000 全收益（H932000）无数据源，小盘基准超额略高估（已在裁决报告注明）

## 一、用户指令
下载完成后**暂停**，不执行后续面板/验证/回测。下次会话从"恢复清单"继续。

## 二、数据终态（16:45 核验通过）
- 全量拉取 **4476/4476 请求，零失败**；红利税行情完成（累计应用除息事件 11,929 个）
- `data/market/` 共 **3937 个代码目录，raw/hfq/hfq_tax 三套齐全率 100%**
- sc 池最新快照 3137 只，缺失 0；lm 池 800 只齐全
- ⚠️ **池快照漂移**：sc_liq 早先解析 3073 只，全量拉取时重解析为 3137 只（+64，疑似上市日期接口
  间歇失败导致次新过滤被跳过，同日快照被覆盖）。**恢复时第一步重新 resolve 并确认次新过滤生效**；
  建议把上市日期缓存进仓库避免接口抖动。数据仓库对两个版本都全覆盖，不影响续跑。

## 三、恢复清单（下次会话按序执行）
1. **重解析池并核验**（数据已就绪，无需再拉）：
   ```bash
   python -c "from pipelines.universe import resolve; resolve('sc_liq')"   # 确认次新过滤无告警
   tail reports/fetch_sc_full.log    # 已见"完成，失败 0"
   ```
   若次新过滤告警（上市日期接口失败）：重试或缓存上市日期；仓库数据对 3073/3137 两版全覆盖
2. **G1 全量复核**（脚本已就绪，数据全后自动变全量）：
   ```bash
   python research/sc_liq/pilot_validate.py
   ```
   门槛：≥2 因子达标（|IC|≥0.02、对齐IR≥0.3、正率>55%，双中性不重叠季末口径）
3. **待编写**：sc walk-forward + 压力回测脚本（用 core.pipeline 通用函数）：
   - 权重∝对齐IR（预注册规则）；测试年 2023–2026，训练窗=之前年份
   - 成本档案 `config/costs/smallcap.yaml`：滑点0.3%（敏感性0.5%）、参与率≤10%、T+1、红利税
   - 基准：中证2000（932000，`core.data.get_index`）+ 池等权
   - 门槛 G2：OOS 超额扣成本 >3pp/年；G3：2024 微盘股灾段可解释、成交率真实
   - 报告冷门股成交达成率（参与率约束拒单情况）+ 容量估算
4. **裁决**：通过→`config/rules/sc_*_v1.yaml`(validated)+`portfolios.yaml`加第三组合；
   不通过→否决报告存档。更新 `research/sc_liq/PREREG.md` 第7节裁决记录。

## 四、已完成里程碑（全部 git 提交）
| 阶段 | 结论 |
|---|---|
| 环境/筛选器v1 | akquant+akshare 验证；v1 七因子权重**被证伪**（legacy/） |
| lm 因子验证 | 有效=现金含量+低PB+低PE（行业中性）；ROE/增速无效 |
| lm 回测+WF | 样本外 v2 +112%/v3 +79%（2023–2026），纯选股超额 3–7pp/年 |
| 批次A修正 | TTM+红利税+金融股区分；**规格敏感性**：v2 的 2026 优势是规格运气 |
| 批次B/C | 全收益基准（股息~2.6pp/年）、成本稳健（滑点0.3%仍+4.3pp）、15项测试 |
| 通用架构 | Pool×Rule×Portfolio 三层正交，回归逐位一致 PASS |
| sc 试点 | **G1 PASS 5/6**：低换手 IC-0.142/IR1.82、低波-0.116、低PB-0.077、现金TTM+0.032、反转-0.054 |

## 五、关键注意事项（下次必读）
1. **小盘 IC 量级是 lm 的 3 倍，IR 高得反常**——全量+WF 复核前不当真；低换手/低波因子选难交易股，**成本与参与率是生死线**
2. size 因子双中性=自我抵消（方法假象），用行业中性口径（IC -0.073）
3. **lm 现金含量因子近24月双口径衰减预警**（TTM IC 已转负），PB/PE 健康；2027-01 首调后按季复测
4. lm 模拟盘双规格空仓中，**2027-01 首个交易日**首次建仓（run_daily.py 自动校验窗口）
5. 运行一律用 `~/.local/share/venvs/quant/bin/python`；日常入口 `pipelines/run_daily.py`
6. 架构/扩展方式见 `docs/ARCHITECTURE.md`；预注册纪律见 `research/sc_liq/PREREG.md`

## 六、关键文件索引
- 配置：`config/{pools,rules,costs}/*.yaml`、`config/portfolios.yaml`
- 引擎：`core/{schema,data,factors,pipeline,portfolio,monitor}.py`
- 数据：`data/market/{code}/`、`data/fundamentals/`、`data/panels/{pool}/`、`data/universe/{pool}/`
- lm 研究结果：`research/output/`（v3-correction-report、batch-bc-report 等 HTML）
- sc 试点：`research/sc_liq/{PREREG.md,pilot_results.json,pilot_validate.py}`
- 模拟盘：`portfolios/{lm_v2_paper,lm_v3_paper}/`
- 最新 git：`0d69b9d`（并发提速+试点G1）

## 十、全面审核与修复（2026-12-26）

审核发现并修复（git 提交见该日记录）：
1. **调仓窗口日历缺陷**：`first_trading_day` 依赖只到"已更新交易日"的指数日历，2027-01-04 会误判"等待首个交易日"而静默错过首调。
   修复：`core/data.update_trade_calendar`（akshare 前瞻日历缓存 `data/calendar/trade_dates.parquet`）+ `portfolio.trading_calendar` 取日历∪指数并集；
   `run_daily` 启动自动刷新 000300 与日历；日历未覆盖本月时明确报"无法判定窗口"（不再静默等待）
2. **模拟盘先清仓再全买重复计费**（同目标重复调仓 0.30%/次，月度≈3.3%/年，与回测差额调仓口径不一致）。
   修复：`do_rebalance` 改**差额调仓**（目标股数按最近整手，只交易差额）；单元测试覆盖"同目标 0 交易/漂移只动差额"
3. **调仓日快照可能用旧**：`get_spot(force=True)` + `run_daily` 强制刷新；调仓日盘中运行给出警告；非交易日回退最近交易日记净值
4. **hfq_tax 落后 hfq 4 只**（600519/000166/601619/603883，手工冒烟留下的陈旧税行情）：已补建；
   `update_data` 的 check_freshness 纳入 hfq_tax，并自动补建"hfq_tax 落后于 hfq"的代码
5. **模拟盘分红入账**：`credit_dividends`（除息前已持有 → 派息×(1-10%)入现金，幂等）；消除"NAV 不计分红 vs 基准含分红"的口径不对称
6. **测试污染**：`test_mark_to_market...` 先重定向 PORT_DIR 再 init_state（不再写真实 portfolios/t3）；清理残留 t3
7. **熔断接入执行链路**：`run_daily` 调仓前查 circuit_breaker，TRIGGERED_review → 暂停本次调仓（此前仅写日志）
8. **监测一致化**：rolling_ic 改不重叠季末采样；核心因子对齐 IC 转负 → `negative` 状态 + action"停用该因子并全面复盘"
   （不自动改权重）；`screener/MONITORING.md` 按现行架构重写
9. **配置校验**：schema 对未知键/未知 filters/neutralize 键报错；`lm_value_v3` 用 `filters.require_cols` 取代 base_rule 隐式依赖；规则 status 订正
10. 其他：`screen(write=False)` 不落池快照；`ew_nav` 季度再平衡等权；lm 面板重建至 2026-12-31；
    `pipelines/reweight.py` 年度权重重选建议稿脚本（只出报告不改配置）

仍遗留（未做）：research/ 与 core 的回测双实现未统一；分红税仍统一 10%（未分持股期）；
模拟盘未强制 smallcap 参与率上限（100万规模不触发）；年度重选权重仍需人工采纳。
## 十一、第二轮全面审核与修复（2026-12-26 下午）

1. **快照强制刷新兜底**：`get_spot(force=True)` 失败（网络异常）→ 回退现有缓存并告警，不再中断 run_daily（修复上轮引入的回退）
2. **研究口径与生产口径统一（核心发现修复）**：此前 lm 的验证/回测未应用规则筛选（pe≤60、pb≤10、成交额≥5000万、市值≥30亿）——
   平均可打分 640 vs 生产 500、Top25 重合仅 20.9/25、Top2 有 4/31 季不同。新增 `core/filters.py`（生产 screen 与研究共用），
   回测/验证全部改为读仓库 data 面板与行情，旧结果备份 `research/top5*_prefilter.json`
   - **重跑结果（生产口径）**：
     - 因子 IC：composite 0.0418 / IR 0.49 / t 2.70；cash 0.0395/0.37、pb -0.0456/0.18、pe -0.0264/0.11
     - v3 25只 全区间年化 17.5%（旧 21.1%）；WF 2023 -2.6% / 2024 +19.2% / 2025 +44.0% / 2026 -4.6%，
       累计 +59.4% vs 等权 +66.8%，**均值超额 -0.7pp/年（旧 +2.7pp）**
     - lm Top2：季度 WF 均值 -5.0%（超额 -16.4pp）；月度 -0.0%（超额约 -14.8pp）——月度仍优于季度但**均跑输等权**；
       旧"月度+25.1% vs 季度+14.2%"不再成立
     - sc Top3（护栏版）：季度 WF 均值 +41.8%（超额 +34.5pp）vs 月度 +12.9% → sc 结论不变（季度显著优于月度）
   - ⚠️ **结论变化**：lm_v3 在生产筛选口径下样本外无超额（Top2 明显跑输）——lm 模拟盘是否继续/改规则待用户决策
3. **信号时点对齐 T-1**：`screen(asof_date)` 按 asof 日收盘重建截面（价格/成交额/市值/PE/PB 由日线+财报+股本推算），
   财报期按 asof 日 PIT；`run_daily` 调仓窗口用 T-1 收盘出信号（与回测"月末T出信号、次日执行"一致），
   非窗口预览用最新收盘。验证：asof=12-25 与 spot=12-25 截面 Top2/Top3 一致
4. 其他：熔断计算复用（每组合每次运行只算一次）；监测窗口 24→36 个月（不重叠采样 n=12，lm 现金因子由 negative→warn_decay、
   sc 全健康）；`screener/MONITORING.md`、README、ARCHITECTURE 更新

## 十二、lm 规则重研（2026-12-26 下午，预注册 → rejected）
- 目录 `research/lm_rebuild/`：PREREG.md（9 假设预注册）、build_panel.py、g1_validate.py、g2_backtest.py、结果 json
- G1（生产口径、季末不重叠、行业中性、2019–2026）：4/9 达标——低波 vol_60d（IC -0.049/对齐IR 0.47）、
  低换手 turnover_20d（-0.047/0.52）、低PB（-0.038/0.37）、低PE（-0.034/0.33）；
  现金含量 TTM IC 0.0193 略低于 0.02 门槛未过；动量/反转/ROE/毛利率不过
- G2（Top25 季度 WF，standard成本，hfq_tax，基准=池等权季度再平衡零成本）：
  2023 -0.2pp / 2024 -9.3pp / 2025 -25.9pp / 2026 -10.7pp，**均值 -11.5pp/年 → FAIL**
  （WF均值年化 +4.6%，同期基准约 +15%）；Top2 季度 -17.0pp、月度 -13.6pp
- **裁决 rejected**：大中盘池在生产筛选口径下未找到可上线规则；lm_value_v3 已失效且无替代。
  → 建议停用 lm_v3_paper，仅保留 sc_v1_paper（待用户确认后改 portfolios.yaml）

## 十三、全代码审计修复（2026-12-26，第二轮审计）
- 修生产链路：①涨停日已持有的目标股不再被全额卖出（保留现仓）；②旧状态缺 holdings_since 时按 last_rebalance/created 推断，
  分红不再永久漏记；③`update_data --check-only` 改为严格只读（不联网不写文件）；④`load_raw_close(codes=None)` 路径修复；
  ⑤非交易日运行 run_daily 不再按上一交易日触发调仓；⑥最小佣金防负现金（逐手减仓）；⑦快照 0 价按缺价处理；
  ⑧screen 常规分支先算价量因子再统一过滤（require_cols 可引用价量因子）；⑨monitor.rolling_ic 按规则 filters 过滤后再算 IC；
  ⑩reweight 加重生产筛选并显示对齐IR。新增 3 项单测（现 35 项全绿）。
- 修研究脚本：频率对照脚本月度训练样本被 QUARTERS 全局污染（已修，sc 季度+41.8% vs 月度+13.1%，结论不变）；
  月度信号窗补 11 月末；sc 兜底权重误用方向字典已修；lm G2 月度信号窗修正。
- **新发现并修复基准 bug**：`analytical_ew` 漏算跨段（上段末→下段首）收益，2024 国庆后首日暴涨缺口被漏掉 →
  sc 2024 基准由约 -10% 修正为 +0.5%，Top3 均值超额由 +34.5pp 修正为 **+30.1pp**（仍 validated）。
- 遗留（仅记录，不改历史脚本）：research/data 旧副本与 data/ 并存；pilot_validate 重跑会覆盖研究面板；
  build_panel 当月行以月末日期占位（fwd 为 NaN）；旧 screener/legacy 保留历史缺陷（已归档不再使用）。

## 十四、两池因子库研究（factor_hunt，2026-12-26，预注册 → lm rejected / sc 保留现有规则）
- 目录 `research/factor_hunt/`：PREREG.md、build_factors.py（30 因子库：20 价量 + 10 基本面）、g1_discover.py、g2_oos.py
- 发现期 2019–2022：lm 13/30 达标、sc 19/30 达标（低换手/低波/低成交额/非流动性占主导）
- 样本外 2023–2026（WF 逐年重选，standard 成本，池等权季度基准）：
  - **lm**：top25 年均超额 **-8.4pp**（-1.2/+5.6/-28.8/-9.1，1/4 跑赢）→ rejected；
    探索补充：高波动/高换手/动量/52周高/股息/低PB 单因子 Top25 及均线择时叠加也未跑赢（explore_lm_alt.log）
  - **sc**：top30 +8.1pp（3/4 跑赢）、top10 +16.4pp、top3 +29.0pp → 过门槛但显著弱于现有 sc_lowturn_v1（+30.1pp）→ 不替换
- 结论：lm 两个池内找不到可上线规则（两轮预注册均 rejected）；sc 现有规则仍为最优。
  → 建议：停用 lm_v3_paper（无有效规则），仅保留 sc_v1_paper（待用户确认）

### 十四补充：lm 探索性候选规则（2026-12-26）
- 发现 `amihud_20d`(高)+`amount_20d`(低) 等权 Top25 在 2023-2026 样本外：年化 [4.5, 33.2, 40.6, 5.3]%，
  超额均值 +4.8pp（3/4 年胜）；滑点 0.3% 仍 +3.9pp；Top10 +8.3pp；Top50 -0.9pp
- ⚠️ 该规则属"看过OOS后的二次探索"，非严格预注册；已落配置 `config/rules/lm_liq_v1.yaml`（status: candidate）
  并在 `pipelines/screen.py` 支持其两个价量因子、在 `data/panels/lm300500` 面板补齐因子库列；
  **未加入 portfolios.yaml**（是否建模拟盘待用户决定；建议同时停用失效的 lm_v3_paper）
- 当前可筛出预览 Top10：华测导航、萤石网络、盛龙股份、国网信通、惠科股份、三星电气、玲珑轮胎、中策橡胶、科博达、沪农商行


## 十五、5只 × 频率 × 持仓 网格分析（2026-12-26，探索性）

用户要求两池各选 5 只，同时考察频率与持仓数 → `research/grid5/`（脚本/结果/REPORT.md；汇总 summary.csv）。
- **调仓频率：两池均季度显著优于月度**（sc 5只：季度 +50.3pp vs 月度 +21.5pp；lm 5只：季度 +13.2pp vs 月度 -5.4pp）。
- **持仓数量：越集中超额越高、回撤同步放大**：sc top5/10/30 = +50.3/+25.8/+13.2pp（均 4/4 胜）；
  lm_liq_v1 top5/10/25 = +13.2/+8.3/+4.8pp（top5 仅 2/4 胜，回撤 -29.3%）。
- **因子方案**：sc 现役 6 因子最强（hunt_ir 5只 +12.5 弱于它）；lm 仅 lm_liq_v1 为正（lm_value_v3 -1.9、hunt_ir -17.4）。
- 稳健性：滑点加压（lm 0.1→0.3%、sc 0.3→0.5%）超额几乎不变（+13.2→+11.9 / +50.3→+48.4）。
- 当前 5 只预览（12-25）：lm 华测导航/萤石网络/盛龙股份/国网信通/惠科股份；sc 富瑞特装/全柴动力/通用股份/永利股份/安宁股份。
- 局限：探索性网格（30 配置多重检验），非预注册；sc top5 超高收益含少数大牛股运气；5只单票 20% 尾部风险大。
- 建议（待用户确认）：两池都用季度调仓、各 5 只等权 20%；sc_v1_paper 持仓 3→5；lm_v3_paper 停用，新建/替换为 lm_liq_v1 top5 季度组合。


## 十六、组合配置切换为「两池各5只 · 季度」（2026-12-26，用户确认）

- `config/portfolios.yaml`：
  - 停用 `lm_v3_paper`（lm_value_v3 标 retired，目录保留存档）
  - 新建 `lm_liq_paper`：lm300500 × lm_liq_v1（候选规则），`top_n: 5`，季度
  - `sc_v1_paper`：`top_n` 3→5，季度（规则不变）
- 两组合各 100 万虚拟资金，空仓待命；首次建仓 2027-01 首个交易日（1 月为季度窗口）
- 验证：35 项测试全绿、回归 PASS、run_daily 端到端通过（两组合 screen Top5 正常、监测正常）
- 当前预览（12-25 收盘 asof 重建）：
  - lm_liq_paper：华测导航 300627、萤石网络 688475、盛龙股份 001257、国网信通 600131、惠科股份 001399
  - sc_v1_paper：富瑞特装 300228、全柴动力 600218、通用股份 601500、永利股份 300230、常熟汽饰 603035
- 注：lm_liq_v1 为探索性候选（非严格预注册），靠模拟盘前瞻确认；sc 为已验证规则仅改持仓数


## 十七、第三轮全面审核修复（2026-12-26，用户「有问题就全部修理」）

1. **研究↔生产股票集合口径统一（P1）**
   - 根因：sc 研究面板只有旧 2868 只（缺当前池新进的 169 只）；且研究 `market_cap` 用流通市值代理、生产 asof 用总市值
     → 2026-11-30 同一时点可打分 1710 vs 1886（差176=缺行95+市值口径81），sc Top5 差 3 只。
   - 修复：`pipelines/rebuild_panel.py`（规范重建入口：当前池代码 → build_panel → sc 价量列 → 30因子库 → 合列回面板）
     重建两池面板与因子库（sc 252,824 行/3037 只；lm 800 只）；`pipelines/screen.py` asof 分支 `market_cap` 改为
     流通市值代理（price×成交量/换手率，与研究面板 size 同公式）。
   - 复验：2026-11-30 与 2026-06-30 两时点，两池 screen(asof) 与面板 Top5、可打分数**完全一致**（lm 594/594、532/532；sc 1792/1792、1833/1833）。
2. **重算 5只网格与压力测试（新面板/新口径）**
   - sc_lowturn_v1 top5 季度：+29.0pp/年（4/4 胜；年收益 11.7/12.6/99.2/38.0；最差回撤 -33.6%），滑点0.5% 仍 +27.1pp；
     top10 +25.1、top30 +12.5；月度 top5 仅 +7.4（2/4）。初版 +50.3pp 系旧面板偏乐观，已订正 REPORT/PREREG/README。
   - lm_liq_v1 top5 季度 +13.2pp（2/4 胜，与初版一致，lm 不受影响）；hunt_ir sc top5 +16.0pp。
   - 结论方向不变：季度>>月度、越集中超额越高但回撤放大、sc 现役规则仍最优。
3. **监测防崩溃（P2）**：`core/monitor.rolling_ic` 遇面板缺因子列时降级为 `no_data(面板缺该因子列)` 而非 KeyError；
   `rebuild_panel.py` 保证重建后扩展列（amihud_20d/amount_20d 等）齐全。
4. **文档/小项**：ARCHITECTURE 轨道表更新（双5只季度、lm_v3 retired）；`run_daily --portfolio 无效ID` 明确提示并退出；
   网格 results.json 全量重算（max_drawdown 无缺失）；新增 2 项单元测试（asof 流通市值公式、监测缺列降级）→ **37 项全绿**。
5. 口径统一后当前预览（12-25 asof）：lm_liq_paper 华测导航/萤石网络/国网信通/惠科股份/三星电气；
   sc_v1_paper 富瑞特装/全柴动力/通用股份/迈赫股份/安宁股份（原盛龙股份、永利股份、常熟汽饰因市值口径对齐换出）。
