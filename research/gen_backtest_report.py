"""生成阶段3回测报告 HTML（数据从 report_data.json 注入，避免手写大数组）。"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "output"
data = json.load(open(OUT / "report_data.json", encoding="utf-8"))
r = data["results"]


def pct(k, field="total_return"):
    return round(r[k][field] * 100, 1)


years = [2023, 2024, 2025, 2026]
oos = {
    "strategy": [pct(f"wf_{y}") for y in years],
    "ew": [pct(f"ew_{y}") for y in years],
    "hs300": [pct(f"hs300_{y}") for y in years],
}
excess_ew = [round(a - b, 1) for a, b in zip(oos["strategy"], oos["ew"])]
wf_weights = {str(y): r[f"wf_{y}"].get("weights", {}) for y in years}

payload = {
    "dates": data["dates"],
    "eqS": data["equity_strategy"],
    "eqE": data["equity_ew"],
    "eqH": data["equity_hs300"],
    "years": [str(y) + ("*" if y == 2026 else "") for y in years],
    "oos": oos,
    "excessEW": excess_ew,
}

html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>选股策略回测与样本外检验报告（阶段3）</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;margin:0;padding:24px;line-height:1.65}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:22px;font-weight:600;margin:0 0 4px}
h2{font-size:17px;font-weight:600;margin:32px 0 12px;border-left:4px solid #378ADD;padding-left:10px}
.meta{color:#777;font-size:13px;margin-bottom:20px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:18px 20px;margin-bottom:16px}
.tldr{display:flex;gap:14px;flex-wrap:wrap}
.kpi{flex:1;min-width:200px;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px}
.kpi .num{font-size:23px;font-weight:600;margin:4px 0}
.kpi .lbl{font-size:13px;color:#777}
.red{color:#c0392b}.green{color:#1e8449}.blue{color:#185FA5}
table{width:100%;border-collapse:collapse;font-size:13px;background:#fff}
th,td{border:1px solid #e5e7eb;padding:7px 10px;text-align:center}
th{background:#f0f4f8;font-weight:600}
.chart{width:100%;height:360px}
.note{font-size:12px;color:#888;margin-top:8px}
ul{margin:6px 0;padding-left:22px}
.footer{font-size:12px;color:#888;margin-top:28px;border-top:1px solid #e5e7eb;padding-top:14px}
</style>
</head>
<body>
<div class="wrap">
<h1>选股策略回测与样本外检验报告（阶段3）</h1>
<div class="meta">引擎：akquant 0.4.30（Rust 内核）｜ 股票池：沪深300+中证500 当前成分 800 只 ｜ 生成：2026-12-20<br>
规则：季度调仓 Top25 等权、T+1、整手、佣金万2.5(最低5元)、印花税历史税率(卖出)、过户费0.001%、滑点0.1%、涨停收盘股剔除</div>

<div class="tldr">
<div class="kpi"><div class="lbl">样本外累计（2023–2026.12）</div><div class="num red">+112.1%</div><div class="lbl">年化约 20.8%，权重仅用历史数据逐年重选</div></div>
<div class="kpi"><div class="lbl">同期等权基准 / 沪深300</div><div class="num blue">+66.7% / +5.2%</div><div class="lbl">纯选股超额约 7pp/年（vs 等权）</div></div>
<div class="kpi"><div class="lbl">样本外胜率（vs 等权）</div><div class="num">3 / 4 年</div><div class="lbl">2023 年跑输等权 2.7pp——失效年份真实存在</div></div>
</div>
<div class="card" style="margin-top:16px">
<b>核心结论：</b>修订组合（现金含量+低PB+低PE，行业中性）<b>通过样本外检验</b>：4 年全部跑赢沪深300，3/4 年跑赢等权基准。
但必须拆解收益来源：相对沪深300 的巨大超额中，<b>大部分来自等权/中盘风格暴露，纯选股超额约 4–7pp/年</b>，且年度波动大。
这是一个"统计上成立、幅度温和"的选股策略，不是暴利策略。
</div>

<h2>一、全区间回测（2019-07 ~ 2026-12，修订权重，样本内参考）</h2>
<div class="card">
<table>
<tr><th>组合</th><th>总收益</th><th>年化</th><th>Sharpe</th><th>最大回撤</th></tr>
<tr><td>策略 Top25（修订权重）</td><td class="red">+254.1%</td><td>+18.5%</td><td>0.87</td><td>-24.5%</td></tr>
<tr><td>股票池等权（同成本）</td><td>+179.7%</td><td>+14.8%</td><td>0.66</td><td>-26.2%</td></tr>
<tr><td>沪深300 买入持有</td><td>+0.4%</td><td>+0.1%</td><td>-0.10</td><td>-45.6%</td></tr>
</table>
<div class="note">等权基准与策略同引擎同成本（1亿资金保证800只全部可买整手）。策略相对等权的超额仅 +3.7pp/年——与因子 IC 0.048 的温和效力一致；相对沪深300 的 +18.4pp/年大部分是风格与市值暴露。</div>
</div>
<div class="card"><div id="chartEq" class="chart"></div>
<div class="note">净值曲线（2019-07-01 = 1）。策略首个调仓日 2019-07-01（此前现金）；2022 年回撤与 2024 年初风格冲击均清晰可见。</div></div>

<h2>二、Walk-forward 样本外检验（核心证据）</h2>
<div class="card">
每年仅用<b>之前年份</b>数据按事先固定规则重选因子定权重（3月行业中性 |IC|≥0.02 且对齐 IR≥0.3，权重∝IR），测试年独立回测：
<table style="margin-top:10px">
<tr><th>测试年</th><th>训练窗选出的权重</th><th>策略</th><th>等权基准</th><th>沪深300</th><th>超额(vs等权)</th></tr>
<tr><td>2023</td><td>现金含量 100%</td><td>+1.3%</td><td>+4.0%</td><td>-11.7%</td><td class="green">-2.7pp</td></tr>
<tr><td>2024</td><td>现金含量 65% + 低PB 35%</td><td class="red">+28.6%</td><td>+18.8%</td><td>+16.2%</td><td class="red">+9.8pp</td></tr>
<tr><td>2025</td><td>现金含量 61% + 低PB 39%</td><td class="red">+42.8%</td><td>+39.1%</td><td>+21.2%</td><td class="red">+3.7pp</td></tr>
<tr><td>2026*</td><td>现金含量 59% + 低PB 41%</td><td class="red">+14.0%</td><td>-3.0%</td><td>-15.4%</td><td class="red">+17.0pp</td></tr>
</table>
<div class="note">*2026 截至 12-18。低PE 在训练窗中从未单独达标，被样本外机制自动降出——这正是防过拟合设计在起作用。现金含量因子在所有训练窗稳定入选。</div>
</div>
<div class="card"><div id="chartOOS" class="chart"></div></div>
<div class="card"><div id="chartExcess" class="chart"></div>
<div class="note">2023 年单因子（仅现金含量）组合跑输等权——因子失效年份真实存在，样本外不是年年赚钱。</div></div>

<h2>三、结果可信度校验</h2>
<div class="card">
<ul>
<li><b>独立交叉验证：</b>用纯 pandas 手工模拟 2024 年（独立执行与记账）：+26.87% vs akquant +28.62%，差 1.75pp（整手取整/现金处理细节），最大回撤几乎一致（-12.26% vs -12.40%）——收益非引擎假象。</li>
<li><b>PIT 对齐：</b>财报按法定披露截止日可用（一季报/年报→5-1，中报→9-1，三季报→11-1），抽查确认无未来函数。</li>
<li><b>成本完整：</b>佣金/印花税(含2023-08减半)/过户费/滑点/T+1/整手全部计入；涨停收盘股剔除（近似）。</li>
<li><b>等权基准修正：</b>初版等权因资金不足大量持仓为现金导致基准失真，已用 1 亿资金重跑修正。</li>
</ul>
</div>

<h2>四、局限（读结论前必看）</h2>
<div class="card">
<ul>
<li><b>幸存者偏差：</b>股票池为当前成分股，历史退市/被剔除股票不在内，所有数字整体偏乐观。</li>
<li><b>候选集事后选择：</b>7 个候选因子是看过全段数据后定的；WF 只保证权重逐年重选，候选集本身仍有样本内成分。</li>
<li><b>风格暴露：</b>低PB+现金含量天然偏银行/煤炭/公用事业等深度价值，2023–2026 恰是 A 股价值风格占优区间；风格逆转年份（如 2020 核心资产泡沫）可能大幅跑输。</li>
<li><b>涨停/停牌近似：</b>用收盘价封板近似"买不进"，未模拟排队；停牌股沿用前价。</li>
<li><b>容量与冲击：</b>Top25 均为大中盘、季度调仓，小资金容量无虞；大资金需另测冲击成本。</li>
</ul>
</div>

<h2>五、结论与下一步（阶段4）</h2>
<div class="card">
<b>判定：样本外达标，可进入工程化与模拟盘。</b>预期定位：相对分散等权组合 4–7pp/年的选股超额 + 价值风格暴露；相对沪深300 的超额大部分是风格钱，别当成选股能力。
<ul>
<li>更新 screener 权重为修订版（现金含量40/低PB35/低PE25，行业中性化），调仓周期改季度</li>
<li>模拟盘跟踪 1–3 个月：每季出候选池 + 实际成交假设核对</li>
<li>持续监测因子 IC 衰减与价值风格拥挤度；连续两季跑输等权触发复盘</li>
</ul>
</div>

<div class="footer">
数据来源：akshare（腾讯日线 hfq、东财季度业绩报表 2018Q1–2026Q3、中证指数官网成分股、新浪沪深300指数），2026-12-20 取数。回测引擎 akquant 0.4.30。脚本：research/backtest_strategy.py、crosscheck_2024.py。<br><br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。
</div>
</div>

<script>
var DATA = __PAYLOAD__;
var eqChart = echarts.init(document.getElementById('chartEq'));
eqChart.setOption({
  title: { text: '全区间净值（2019-07 = 1）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  legend: { data: ['策略Top25', '股票池等权', '沪深300'], top: 28 },
  grid: { left: 55, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: DATA.dates },
  yAxis: { type: 'value', name: '净值', scale: true },
  series: [
    { name: '策略Top25', type: 'line', data: DATA.eqS, showSymbol: false, lineStyle: { width: 2, color: '#c0392b' }, itemStyle: { color: '#c0392b' } },
    { name: '股票池等权', type: 'line', data: DATA.eqE, showSymbol: false, lineStyle: { width: 1.5, color: '#378ADD' }, itemStyle: { color: '#378ADD' } },
    { name: '沪深300', type: 'line', data: DATA.eqH, showSymbol: false, lineStyle: { width: 1.5, color: '#888780' }, itemStyle: { color: '#888780' } }
  ]
});
var oosChart = echarts.init(document.getElementById('chartOOS'));
oosChart.setOption({
  title: { text: '样本外分年度收益（%）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  legend: { data: ['策略', '等权基准', '沪深300'], top: 28 },
  grid: { left: 50, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: DATA.years },
  yAxis: { type: 'value', name: '%' },
  series: [
    { name: '策略', type: 'bar', data: DATA.oos.strategy, itemStyle: { color: '#c0392b' }, label: { show: true, position: 'top', fontSize: 11 } },
    { name: '等权基准', type: 'bar', data: DATA.oos.ew, itemStyle: { color: '#378ADD' } },
    { name: '沪深300', type: 'bar', data: DATA.oos.hs300, itemStyle: { color: '#b4b2a9' } }
  ]
});
var exChart = echarts.init(document.getElementById('chartExcess'));
exChart.setOption({
  title: { text: '样本外超额收益（vs 等权基准，pp）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' },
  grid: { left: 50, right: 20, top: 50, bottom: 40 },
  xAxis: { type: 'category', data: DATA.years },
  yAxis: { type: 'value', name: 'pp' },
  series: [{
    type: 'bar',
    data: DATA.excessEW.map(function(v){ return { value: v, itemStyle: { color: v >= 0 ? '#c0392b' : '#1e8449' } }; }),
    label: { show: true, position: 'top', formatter: function(p){ return (p.value > 0 ? '+' : '') + p.value; }, fontSize: 11 }
  }]
});
window.addEventListener('resize', function(){ eqChart.resize(); oosChart.resize(); exChart.resize(); });
</script>
</body>
</html>
"""

html = html.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
out = OUT / "backtest-report-20261220.html"
out.write_text(html, encoding="utf-8")
print("已生成:", out)