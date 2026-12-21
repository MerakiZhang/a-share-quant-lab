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
- 模拟盘 NAV 不计分红现金（研究端 hfq_tax 已含税建模，纸面 NAV 略低估总收益）——已知简化
- 监测熔断的等权基准用 hfq（含税前口径）——与策略税后口径有微小差异，方向保守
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