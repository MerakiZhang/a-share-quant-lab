# 项目进度交接记录（暂停点）

**记录时间：2026-12-20 16:20 ｜ 状态：sc_liq 全量数据拉取中，完成后暂停，研究流程下次继续**

## 一、用户指令
下载完成后**暂停**，不执行后续面板/验证/回测。下次会话从"恢复清单"继续。

## 二、当前后台任务
- **任务 xqlGWN**：`pipelines/fetch.py --pool sc_liq --workers 5 --tax`
  - 日志：`reports/fetch_sc_full.log`；进度文件：`reports/fetch_sc_liq.json`
  - 16:20 时点：2000/4476 请求，零失败，并发 5，预计 **16:40 完成**
  - 完成后自动构建红利税行情（hfq_tax）
  - 预期终态：`data/market/` 共 **3873** 个代码目录（800 lm + 3073 sc），每个含 raw/hfq/hfq_tax

## 三、恢复清单（下次会话按序执行）
1. **核验数据完整性**：
   ```bash
   tail reports/fetch_sc_full.log          # 应见"[增量拉取] 完成，失败 0"与"[税务行情] 完成"
   cat reports/fetch_sc_liq.json           # failed 列表应为空或极少
   ls data/market | wc -l                  # 应≈3873
   ```
   若有失败：重跑 `python pipelines/fetch.py --pool sc_liq --workers 5 --tax`（断点续传自动补缺）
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