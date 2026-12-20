"""生成批次A修正版（v3）对照报告。"""
import json
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "output"
v2 = json.load(open(OUT / "backtest_results.json", encoding="utf-8"))
v3 = json.load(open(OUT / "backtest_v3_results_renorm.json", encoding="utf-8"))
v3x = json.load(open(OUT / "backtest_v3_results_exclude.json", encoding="utf-8"))
val = json.load(open(OUT / "v3_validation.json", encoding="utf-8"))


def norm(path):
    s = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0]
    s.index = s.index.tz_localize(None)
    s = s[(s.index >= "2019-07-01") & (s.index <= "2026-12-18")]
    return (s / s.iloc[0]).round(4)


eq2 = norm(OUT / "equity_full_revised.csv")
eq3 = norm(OUT / "equity_full_v3_renorm.csv")
eq3 = eq3.reindex(eq2.index).ffill()
dates = [d.strftime("%Y-%m-%d") for d in eq2.index]

years = [2023, 2024, 2025, 2026]
wf2 = [round(v2[f"wf_{y}"]["total_return"] * 100, 1) for y in years]
wf3 = [round(v3[f"wf_v3_{y}_renorm"]["total_return"] * 100, 1) for y in years]
ew = [round(v2[f"ew_{y}"]["total_return"] * 100, 1) for y in years]
ex2 = [round(a - b, 1) for a, b in zip(wf2, ew)]
ex3 = [round(a - b, 1) for a, b in zip(wf3, ew)]
cum2 = round((np_prod := __import__("numpy").prod([1 + x / 100 for x in wf2]) - 1) * 100, 1)
cum3 = round((__import__("numpy").prod([1 + x / 100 for x in wf3]) - 1) * 100, 1)

payload = {"dates": dates, "eq2": eq2.tolist(), "eq3": eq3.reindex(eq2.index).ffill().tolist(),
           "years": [str(y) + ("*" if y == 2026 else "") for y in years],
           "wf2": wf2, "wf3": wf3, "ew": ew, "ex2": ex2, "ex3": ex3}

html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>批次A修正版报告：v2 vs v3（2026-12-20）</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;margin:0;padding:24px;line-height:1.65}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:21px;font-weight:600;margin:0 0 4px}
h2{font-size:16px;font-weight:600;margin:28px 0 10px;border-left:4px solid #378ADD;padding-left:10px}
.meta{color:#777;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;margin-bottom:14px}
table{width:100%;border-collapse:collapse;font-size:13px;background:#fff}
th,td{border:1px solid #e5e7eb;padding:6px 9px;text-align:center}
th{background:#f0f4f8;font-weight:600}
.red{color:#c0392b}.green{color:#1e8449}
.chart{width:100%;height:340px}
.note{font-size:12px;color:#888;margin-top:8px}
ul{margin:6px 0;padding-left:22px}
.footer{font-size:12px;color:#888;margin-top:26px;border-top:1px solid #e5e7eb;padding-top:12px}
</style></head><body><div class="wrap">
<h1>批次A修正版报告：v2 vs v3</h1>
<div class="meta">修正项：现金含量TTM化 ｜ 红利税10%建模 ｜ 金融股仅PB/PE打分 ｜ 显著性按不重叠口径 ｜ 去除未来可交易条件<br>
数据：800只成分股 2019–2026，30,768个除息事件（6,121个应用于股票池）｜ 生成：2026-12-20</div>

<div class="card"><b>核心结论（先读这段）：</b>四项修正全部落地并验证。修正后<b>样本外超额反而收窄</b>：
v2 的强劲样本外（尤其 2026 +14%）对因子定义敏感，换成理论上更干净的 TTM 口径后 2026 变为 -1.1%。
这说明 v2 数字含有规格运气成分。<b>当前最可信的估计：纯选股超额约 3–7pp/年（随规格波动），不重叠 t≈2.3–2.7</b>。
策略有效但温和、且对定义敏感——这正是必须模拟盘验证的原因。</div>

<h2>一、修正内容验证</h2>
<div class="card"><table>
<tr><th>修正项</th><th>验证结果</th></tr>
<tr><td>红利税建模</td><td>高股息股抽查：工商银行 0.59%/年、中国石化 0.66%/年、中国石油 0.51%/年 —— 量级正确</td></tr>
<tr><td>现金含量 TTM 化</td><td>单因子不重叠 IC 从累计口径 ~0.022 提升到 <b>0.033</b>（季节性消除，因子本身变强）</td></tr>
<tr><td>金融股区分</td><td>renorm（仅PB/PE打分）为主方案；exclude（整体剔除）全区间对照更高（24.0%年化）但属样本内，不追</td></tr>
<tr><td>未来可交易条件</td><td>面板保留缺失行（69,581行），影响面实测仅0.04%，已消除</td></tr>
</table></div>

<h2>二、全区间对照（样本内参考，2019-07 ~ 2026-12）</h2>
<div class="card"><table>
<tr><th>版本</th><th>总收益</th><th>年化</th><th>Sharpe</th><th>最大回撤</th></tr>
<tr><td>v2（累计现金含量，无红利税）</td><td>+254.1%</td><td>18.5%</td><td>0.87</td><td>-24.5%</td></tr>
<tr><td>v3 renorm（TTM+红利税+金融区分）</td><td>+296.0%</td><td>21.1%</td><td>0.97</td><td>-23.1%</td></tr>
<tr><td>v3 exclude（剔除金融，对照）</td><td>+369.7%</td><td>24.0%</td><td>1.10</td><td>-23.9%</td></tr>
</table>
<div class="note">全区间为样本内参考。v3 更高不代表更好——选股集合变了，样本内数字不能用来选规格。</div></div>
<div class="card"><div id="chartEq" class="chart"></div></div>

<h2>三、样本外对照（核心证据，权重逐年仅用历史数据重选）</h2>
<div class="card"><table>
<tr><th>测试年</th><th>v2 策略</th><th>v3 策略</th><th>等权基准</th><th>v2 超额</th><th>v3 超额</th></tr>
<tr><td>2023</td><td>+1.3%</td><td>+0.1%</td><td>+4.0%</td><td class="green">-2.7pp</td><td class="green">-3.9pp</td></tr>
<tr><td>2024</td><td>+28.6%</td><td>+23.6%</td><td>+18.8%</td><td class="red">+9.8pp</td><td class="red">+4.8pp</td></tr>
<tr><td>2025</td><td>+42.8%</td><td>+46.9%</td><td>+39.1%</td><td class="red">+3.7pp</td><td class="red">+7.8pp</td></tr>
<tr><td>2026*</td><td>+14.0%</td><td class="green">-1.1%</td><td>-3.0%</td><td class="red">+17.0pp</td><td class="red">+1.9pp</td></tr>
<tr><td><b>累计</b></td><td><b>+112.1%</b></td><td><b>+79.4%</b></td><td>+66.7%</td><td><b>均值+6.9pp/年</b></td><td><b>均值+2.7pp/年</b></td></tr>
</table>
<div class="note">*2026截至12-18。两版均 3/4 年跑赢等权。v3 训练窗选权：现金含量(TTM) 全部入选，低PB 2024起入选，低PE 从未达标。</div></div>
<div class="card"><div id="chartWF" class="chart"></div></div>
<div class="card"><div id="chartEx" class="chart"></div>
<div class="note">2026 年是规格敏感性的集中体现：累计口径 +14% vs TTM口径 -1.1%。没有哪个规格"应该"更好——只能靠未来数据（模拟盘）裁决。</div></div>

<h2>四、因子显著性（不重叠口径，3月持有）</h2>
<div class="card"><table>
<tr><th>因子/组合</th><th>IC</th><th>IR</th><th>正率</th><th>t值</th></tr>
<tr><td>现金含量 TTM（单因子）</td><td>+0.033</td><td>0.33</td><td>55%</td><td>1.79</td></tr>
<tr><td>v3 综合（行业中性+金融区分）</td><td>+0.038</td><td>0.43</td><td>55%</td><td>2.30</td></tr>
<tr><td>v2 综合（对照，不重叠重算）</td><td>+0.045</td><td>0.51</td><td>—</td><td>2.72</td></tr>
</table>
<div class="note">v3 综合五分层 Q5-Q1 = +0.96%/季（v2 为 +0.83），顶部效应略强但中部凹陷仍在。单因子 IC 为原始口径（未行业中性），综合为中性化口径。</div></div>

<h2>五、结论与建议</h2>
<div class="card"><ul>
<li><b>不追样本内更高的规格</b>（exclude 24% 年化是样本内数字，追它就是过拟合）。</li>
<li><b>建议模拟盘并行跑 v2/v3 两个规格</b>（各100万虚拟资金），用未来数据直接度量规格敏感性，避免在历史数据里反复挑规格（数据挖掘）。</li>
<li>当前最可信预期：纯选股超额 3–7pp/年 + 价值风格暴露；任何"年化20%+"的解读都要减去风格与规格运气。</li>
<li>批次B（全收益基准/小行业修复/成本敏感性）与批次C（工程加固）继续按计划推进。</li>
</ul></div>

<div class="footer">数据来源：akshare（腾讯日线、东财业绩报表与分红方案、中证指数成分股），2026-12-20取数。脚本：build_history.py（TTM面板）、fetch_dividends.py、build_tax_bars.py、validate_v3.py、backtest_v3.py。<br><br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。</div>
</div>
<script>
var D = __PAYLOAD__;
var c1 = echarts.init(document.getElementById('chartEq'));
c1.setOption({
  title: { text: '全区间净值（2019-07=1，样本内参考）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  legend: { data: ['v2', 'v3 renorm'], top: 28 },
  grid: { left: 55, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: D.dates },
  yAxis: { type: 'value', scale: true },
  series: [
    { name: 'v2', type: 'line', data: D.eq2, showSymbol: false, lineStyle: { width: 1.5, color: '#888780' }, itemStyle: { color: '#888780' } },
    { name: 'v3 renorm', type: 'line', data: D.eq3, showSymbol: false, lineStyle: { width: 2, color: '#c0392b' }, itemStyle: { color: '#c0392b' } }
  ]
});
var c2 = echarts.init(document.getElementById('chartWF'));
c2.setOption({
  title: { text: '样本外分年度收益（%）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  legend: { data: ['v2', 'v3', '等权基准'], top: 28 },
  grid: { left: 50, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: D.years },
  yAxis: { type: 'value', name: '%' },
  series: [
    { name: 'v2', type: 'bar', data: D.wf2, itemStyle: { color: '#888780' } },
    { name: 'v3', type: 'bar', data: D.wf3, itemStyle: { color: '#c0392b' } },
    { name: '等权基准', type: 'bar', data: D.ew, itemStyle: { color: '#378ADD' } }
  ]
});
var c3 = echarts.init(document.getElementById('chartEx'));
c3.setOption({
  title: { text: '样本外超额（vs 等权，pp）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  legend: { data: ['v2', 'v3'], top: 28 },
  grid: { left: 50, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: D.years },
  yAxis: { type: 'value', name: 'pp' },
  series: [
    { name: 'v2', type: 'bar', data: D.ex2, itemStyle: { color: '#888780' }, label: { show: true, position: 'top', fontSize: 11 } },
    { name: 'v3', type: 'bar', data: D.ex3, itemStyle: { color: '#c0392b' }, label: { show: true, position: 'top', fontSize: 11 } }
  ]
});
window.addEventListener('resize', function(){ c1.resize(); c2.resize(); c3.resize(); });
</script>
</body></html>"""

html = html.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
out = OUT / "v3-correction-report-20261220.html"
out.write_text(html, encoding="utf-8")
print("已生成:", out)