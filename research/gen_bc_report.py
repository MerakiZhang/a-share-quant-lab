"""批次B/C收官报告（纯表格+CSS，无JS依赖）。"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "output"
r = json.load(open(OUT / "batch_b_results.json", encoding="utf-8"))
v2 = json.load(open(OUT / "backtest_results.json", encoding="utf-8"))
v3 = json.load(open(OUT / "backtest_v3_results_renorm.json", encoding="utf-8"))

slip_rows = ""
for s in ["0.001", "0.002", "0.003"]:
    d = r[f"slip_{s}"]
    slip_rows += (f"<tr><td>{float(s)*100:.1f}%</td><td>{d['v3_annual']*100:.1f}%</td>"
                  f"<td>{d['v2_annual']*100:.1f}%</td><td>{d['ew_annual']*100:.1f}%</td>"
                  f"<td class='red'>{d['v3_excess_pp']:+.1f}pp</td><td>{d['v2_excess_pp']:+.1f}pp</td></tr>")

h_full = r["h00300_full"]
wf_rows = ""
for y in [2023, 2024, 2025, 2026]:
    a = v2[f"wf_{y}"]["total_return"] * 100
    b = v3[f"wf_v3_{y}_renorm"]["total_return"] * 100
    h = r[f"h00300_{y}"]["total"] * 100
    e = v2[f"ew_{y}"]["total_return"] * 100
    wf_rows += (f"<tr><td>{y}{'*' if y==2026 else ''}</td><td>{a:+.1f}%</td><td>{b:+.1f}%</td>"
                f"<td>{e:+.1f}%</td><td>{h:+.1f}%</td></tr>")

html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>批次B/C收官报告：稳健性边界与工程加固（2026-12-20）</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;margin:0;padding:24px;line-height:1.65}}
.wrap{{max-width:1000px;margin:0 auto}}
h1{{font-size:21px;font-weight:600;margin:0 0 4px}}
h2{{font-size:16px;font-weight:600;margin:26px 0 10px;border-left:4px solid #378ADD;padding-left:10px}}
.meta{{color:#777;font-size:13px;margin-bottom:18px}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;margin-bottom:14px}}
table{{width:100%;border-collapse:collapse;font-size:13px;background:#fff}}
th,td{{border:1px solid #e5e7eb;padding:6px 9px;text-align:center}}
th{{background:#f0f4f8;font-weight:600}}
.red{{color:#c0392b}}.green{{color:#1e8449}}
.note{{font-size:12px;color:#888;margin-top:8px}}
ul{{margin:6px 0;padding-left:22px}}
.footer{{font-size:12px;color:#888;margin-top:26px;border-top:1px solid #e5e7eb;padding-top:12px}}
</style></head><body><div class="wrap">
<h1>批次B/C收官报告：稳健性边界与工程加固</h1>
<div class="meta">统一口径：2019-07 ~ 2026-12，红利税后行情，完整交易成本 ｜ 生成：2026-12-20</div>

<div class="card"><b>结论：</b>策略超额对交易成本稳健（滑点升至0.3%仍保留+4.3pp/年）；
全收益基准修正后 vs 沪深300 超额缩水约2.6pp/年（股息口径）；小行业收缩修复经检验未改善因子IR，保留原中性化并留档备选；
工程加固全部落地（git/8项单元测试/依赖锁定/数据断言），测试过程抓出2个真实bug。</div>

<h2>一、全区间统一口径对照（样本内参考）</h2>
<div class="card"><table>
<tr><th>组合</th><th>年化</th><th>超额 vs 等权</th><th>超额 vs 300全收益</th></tr>
<tr><td>v3（TTM+金融区分+红利税）</td><td>{r['slip_0.001']['v3_annual']*100:.1f}%</td><td class="red">+{r['slip_0.001']['v3_excess_pp']:.1f}pp</td><td>+{r['slip_0.001']['v3_annual']*100 - h_full['annual']*100:.1f}pp（大部分为风格）</td></tr>
<tr><td>v2（累计口径+红利税）</td><td>{r['slip_0.001']['v2_annual']*100:.1f}%</td><td>+{r['slip_0.001']['v2_excess_pp']:.1f}pp</td><td>+{r['slip_0.001']['v2_annual']*100 - h_full['annual']*100:.1f}pp</td></tr>
<tr><td>股票池等权（同成本）</td><td>{r['slip_0.001']['ew_annual']*100:.1f}%</td><td>—</td><td>+{r['slip_0.001']['ew_annual']*100 - h_full['annual']*100:.1f}pp</td></tr>
<tr><td>沪深300全收益（H00300，中证官网）</td><td>{h_full['annual']*100:.1f}%</td><td>—</td><td>—</td></tr>
</table>
<div class="note">B1修正：原沪深300价格指数年化0.1% → 全收益2.7%，股息贡献约2.6pp/年。此前 vs 沪深300 的超额被高估同幅度。</div></div>

<h2>二、样本外分年度（权重逐年仅用历史重选）</h2>
<div class="card"><table>
<tr><th>年份</th><th>v2</th><th>v3</th><th>等权</th><th>300全收益</th></tr>
{wf_rows}
</table>
<div class="note">*2026截至12-18。v2累计+112%、v3累计+79%（等权+67%、300全收益约+14%）。规格敏感性显著，双规格模拟盘并行裁决。</div></div>

<h2>三、成本敏感性（B3）</h2>
<div class="card"><table>
<tr><th>滑点</th><th>v3年化</th><th>v2年化</th><th>等权年化</th><th>v3超额</th><th>v2超额</th></tr>
{slip_rows}
</table>
<div class="note">滑点0.1%→0.3%，v3超额仅+4.8→+4.3pp。线性外推盈亏平衡点在滑点~1%以上——远超现实水平，成本稳健性通过。等权基准换手低受滑点影响小。</div></div>

<h2>四、小行业中性化检验（B2）</h2>
<div class="card"><table>
<tr><th>方案</th><th>IC（不重叠）</th><th>IR</th><th>t值</th></tr>
<tr><td>原始行业中性化（采用）</td><td>0.0382</td><td>{r['neutral_plain']['ir']:.2f}</td><td>{r['neutral_plain']['t']:.2f}</td></tr>
<tr><td>小行业收缩 k=5（备选留档）</td><td>0.0384</td><td>{r['neutral_shrink_k5']['ir']:.2f}</td><td>{r['neutral_shrink_k5']['t']:.2f}</td></tr>
</table>
<div class="note">14.9%股票处于&lt;5只的小行业（单股行业因子分恒0）是结构缺陷；收缩修复IC均值不变但IR/t下降（n=29噪音范围内）。按预注册的因子级判据保留原方案，缺陷与备选如实留档，不追组合级表现。</div></div>

<h2>五、工程加固清单（批次C）与遗留边界</h2>
<div class="card"><ul>
<li>✅ git 版本管理（40文件）+ 输出配置哈希；依赖锁定 requirements.txt（akshare 1.20.81 / akquant 0.4.30）</li>
<li>✅ 8项单元测试全绿：PIT对齐/财报期切换/中性化/成本算术/涨停检测/调仓窗口/税因子——<b>抓出2个真实bug</b>（5月1日财报期平局错选旧期；测试IO泄漏污染模拟盘状态）并已修复</li>
<li>✅ 数据层字段断言（接口变更即报错）；akquant 参数声明迁移（消除警告）；实盘PE口径核对（与自算TTM偏差0-4.5%）</li>
<li>✅ 模拟盘升级：双规格并行、首个交易日强制校验、涨停自动剔除、成分缓存90天过期</li>
<li>⚠️ 遗留边界：历史成分股接口不可得（akshare无cons_hist），幸存者偏差无法消除只能明示；实际披露日数据源未接入（PIT用法定截止日，偏保守）；一字板开盘未模拟</li>
<li>⚠️ 实时警报：近24月现金含量双口径均warn_decay（TTM口径IC已转负），PB/PE健康——价值因子有效、现金因子拥挤，下季复测决定降权</li>
</ul></div>

<div class="footer">数据来源：akshare（腾讯/东财/中证指数/新浪），2026-12-20取数。脚本：run_batch_b.py、validate_v3.py、backtest_v3.py、tests/test_core.py。<br><br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。</div>
</div></body></html>"""

out = OUT / "batch-bc-report-20261220.html"
out.write_text(html, encoding="utf-8")
print("已生成:", out)