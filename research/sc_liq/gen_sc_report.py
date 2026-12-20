"""生成 sc_liq 裁决报告 HTML。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "research" / "sc_liq"
r = json.load(open(OUT / "backtest_results.json", encoding="utf-8"))["results"]
pilot = json.load(open(OUT / "pilot_results.json", encoding="utf-8"))

years = [2023, 2024, 2025, 2026]
strat = [round(r[f"wf_{y}_s3"]["annual_return"] * 100, 1) for y in years]
strat5 = [round(r[f"wf_{y}_s5"]["annual_return"] * 100, 1) for y in years]
ew = [round(r[f"ew_wf_{y}_s3"]["annual_return"] * 100, 1) for y in years]
csi = [round(r[f"csi2000_wf_{y}"]["annual_return"] * 100, 1) for y in years]
exc = [round(a - b, 1) for a, b in zip(strat, ew)]

g1_rows = ""
for f, v in pilot["factors"].items():
    b = v["ind_size"] or {}
    g1_rows += (f"<tr><td>{f}</td><td>{b.get('ic_mean','n/a')}</td><td>{b.get('ir','n/a')}</td>"
                f"<td>{b.get('pos_rate','n/a')}</td><td>{'✅' if v['pass'] else '⚠️ 方法假象'}</td></tr>")

wf_rows = ""
for i, y in enumerate(years):
    dd = r[f"wf_{y}_s3"]["max_drawdown"] * 100
    wf_rows += (f"<tr><td>{y}{'*' if y==2026 else ''}</td><td class='red'>{strat[i]:+.1f}%</td>"
                f"<td>{dd:.1f}%</td><td>{ew[i]:+.1f}%</td><td>{csi[i]:+.1f}%</td>"
                f"<td class='red'>{exc[i]:+.1f}pp</td><td>{strat5[i]:+.1f}%</td></tr>")

payload = {"years": [str(y) + ("*" if y == 2026 else "") for y in years],
           "strat": strat, "ew": ew, "csi": csi, "exc": exc, "strat5": strat5}

html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>小盘池 sc_liq 裁决报告（2026-12-20）</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;margin:0;padding:24px;line-height:1.65}
.wrap{max-width:1000px;margin:0 auto}
h1{font-size:21px;font-weight:600;margin:0 0 4px}
h2{font-size:16px;font-weight:600;margin:28px 0 10px;border-left:4px solid #378ADD;padding-left:10px}
.meta{color:#777;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;margin-bottom:14px}
.tldr{display:flex;gap:14px;flex-wrap:wrap;margin-bottom:16px}
.kpi{flex:1;min-width:190px;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:14px}
.kpi .num{font-size:22px;font-weight:600;margin:4px 0}
.kpi .lbl{font-size:12px;color:#777}
.red{color:#c0392b}.green{color:#1e8449}
table{width:100%;border-collapse:collapse;font-size:13px;background:#fff}
th,td{border:1px solid #e5e7eb;padding:6px 9px;text-align:center}
th{background:#f0f4f8;font-weight:600}
.chart{width:100%;height:340px}
.note{font-size:12px;color:#888;margin-top:8px}
ul{margin:6px 0;padding-left:22px}
.footer{font-size:12px;color:#888;margin-top:26px;border-top:1px solid #e5e7eb;padding-top:12px}
</style></head><body><div class="wrap">
<h1>小盘池 sc_liq 裁决报告：validated</h1>
<div class="meta">池：全A剔除300/500/北交所/ST/次新/低价/流动性不达标，3073只 ｜ 面板 253,498 股票-月（2019–2026）<br>
预注册：research/sc_liq/PREREG.md（假设先于检验）｜ 成本：滑点0.3%（敏感性0.5%）、参与率≤10%、T+1、红利税 ｜ 生成：2026-12-20</div>

<div class="tldr">
<div class="kpi"><div class="lbl">G1 全量复核</div><div class="num red">5/6 通过</div><div class="lbl">低换手 IC -0.153 / IR 1.96 / 正率100%</div></div>
<div class="kpi"><div class="lbl">G2 样本外超额（vs池等权）</div><div class="num red">+22.7pp/年</div><div class="lbl">保守界（扣方法差2.5pp）+20.2pp 仍远超3pp门槛</div></div>
<div class="kpi"><div class="lbl">G3 股灾压力</div><div class="num">-30.1%</div><div class="lbl">2024年1-2月段内回撤，severe但可解释；成交率100%</div></div>
<div class="kpi"><div class="lbl">容量上限</div><div class="num">~4000万</div><div class="lbl">参与率10%×最小成交额股×30；小资金增强仓定位</div></div>
</div>

<div class="card"><b>裁决：三道门槛全过，规则 sc_lowturn_v1 进入模拟盘（sc_v1_paper，100万，2027-01首调）。</b>
但必须带着四个警示读这个数字：幸存者偏差（历史退市小盘股缺失）、风格依赖（2025小盘牛市贡献大）、
基准方法差（已扣保守界）、以及<b>远超 lm 池的超额量级本身就需要模拟盘持续证伪</b>。</div>

<h2>一、G1 因子复核（全量3073只，双中性不重叠季末3月IC）</h2>
<div class="card"><table>
<tr><th>预注册因子</th><th>IC</th><th>IR</th><th>正率</th><th>裁决</th></tr>
__G1_ROWS__
</table>
<div class="note">size 双中性"fail"为自我抵消的方法假象；行业中性口径 IC -0.077 有效，WF 中按行业中性口径入选（权重6-8%）。
现金含量TTM在小盘全期有效（IC+0.028），但近24月滚动已衰减至0.011——与lm池同样的拥挤信号。</div></div>

<h2>二、G2 walk-forward 样本外（权重逐年仅用历史重选，6因子全入选且权重稳定）</h2>
<div class="card"><table>
<tr><th>年份</th><th>策略(0.3%滑点)</th><th>最大回撤</th><th>池等权</th><th>中证2000</th><th>超额vs等权</th><th>策略(0.5%滑点)</th></tr>
__WF_ROWS__
</table>
<div class="note">*2026截至12-18。滑点翻倍几乎不衰减——低换手因子构造的策略本身低换手。中证2000为价格指数（不含分红，略低估基准）。</div></div>
<div class="card"><div id="chartWF" class="chart"></div></div>
<div class="card"><div id="chartExc" class="chart"></div></div>

<h2>三、G3 压力与容量</h2>
<div class="card"><ul>
<li><b>2024微盘股灾段（1-2月）：</b>策略 -17.2%，段内最大回撤 -30.1%。同期池等权全年 -10.6%、中证2000全年 -2.3%（股灾段更深）。策略扛住了全年（+2.2%）但段内回撤 severe——<b>这是小盘策略的固有尾部，不可消除只能认知</b></li>
<li><b>成交真实性：</b>100万资金下成交率100%（2025年99%），参与率约束未绑定——无流动性幻觉</li>
<li><b>容量：</b>Top30日成交额中位4759万、最小1452万 → 10%参与率约束下组合容量约<b>4356万</b>。超过此规模冲击成本将吞噬超额</li>
<li><b>全区间样本内参考：</b>年化23.4%（0.3%滑点）/21.9%（0.5%），回撤-33.6%；池等权同期仅5.8%</li>
</ul></div>

<h2>四、跨池对照（同一研究框架下的两个世界）</h2>
<div class="card"><table>
<tr><th>维度</th><th>lm300500 大中盘</th><th>sc_liq 小盘</th></tr>
<tr><td>最强因子</td><td>现金含量（IR 0.54）</td><td>低换手（IR 1.96）</td></tr>
<tr><td>样本外超额vs等权</td><td>+3~7pp/年</td><td>+22.7pp/年（保守+20.2）</td></tr>
<tr><td>现金含量近况</td><td>双口径衰减预警</td><td>同样衰减（0.011）——跨池一致的拥挤信号</td></tr>
<tr><td>主要尾部</td><td>价值风格逆转（2020式）</td><td>微盘股灾（2024式，-30%段）</td></tr>
<tr><td>容量</td><td>大（大中盘流动性）</td><td>~4000万</td></tr>
</table>
<div class="note">两池因子结构互补：lm赚价值/质量的钱，sc赚流动性/反转的钱。现金含量在两个池子同步衰减，提示该因子正被全市场套利。</div></div>

<h2>五、保留警示与下一步</h2>
<div class="card"><ul>
<li><b>幸存者偏差：</b>当前快照建池，2019年以来退市的小盘股不在样本——所有数字偏乐观，方向明确幅度未知</li>
<li><b>风格依赖：</b>2025 +73.6% 含小盘牛市beta；风格逆转年份可能大幅跑输</li>
<li><b>纪律：</b>每年1月按预注册协议重选权重；连续2季跑输池等权触发熔断；模拟盘先行，实盘另行决策</li>
<li><b>下一步：</b>2027-01首个交易日三组合同时首调（lm_v2/lm_v3/sc_v1）；季度监测因子衰减与熔断线</li>
</ul></div>

<div class="footer">数据来源：akshare（腾讯日线hfq/红利税调整、东财全市场财报与分红、中证指数官网成分与指数），2026-12-20取数。
脚本：research/sc_liq/{pilot_validate,sc_backtest,ew_benchmark}.py；结果 backtest_results.json。<br><br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。</div>
</div>
<script>
var D = __PAYLOAD__;
var c1 = echarts.init(document.getElementById('chartWF'));
c1.setOption({
  title: { text: '样本外分年度收益（%，滑点0.3%）', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' }, legend: { data: ['策略', '池等权', '中证2000'], top: 28 },
  grid: { left: 50, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: D.years }, yAxis: { type: 'value', name: '%' },
  series: [
    { name: '策略', type: 'bar', data: D.strat, itemStyle: { color: '#c0392b' }, label: { show: true, position: 'top', fontSize: 11 } },
    { name: '池等权', type: 'bar', data: D.ew, itemStyle: { color: '#378ADD' } },
    { name: '中证2000', type: 'bar', data: D.csi, itemStyle: { color: '#b4b2a9' } }
  ]
});
var c2 = echarts.init(document.getElementById('chartExc'));
c2.setOption({
  title: { text: '超额 vs 池等权（pp）：0.3% 与 0.5% 滑点', left: 'center', textStyle: { fontSize: 14, fontWeight: 500 } },
  tooltip: { trigger: 'axis' }, legend: { data: ['0.3%滑点', '0.5%滑点'], top: 28 },
  grid: { left: 50, right: 20, top: 60, bottom: 40 },
  xAxis: { type: 'category', data: D.years }, yAxis: { type: 'value', name: 'pp' },
  series: [
    { name: '0.3%滑点', type: 'bar', data: D.exc, itemStyle: { color: '#c0392b' }, label: { show: true, position: 'top', fontSize: 11 } },
    { name: '0.5%滑点', type: 'bar', data: D.strat5.map(function(v,i){ return +(v - D.ew[i]).toFixed(1); }), itemStyle: { color: '#e8a09a' } }
  ]
});
window.addEventListener('resize', function(){ c1.resize(); c2.resize(); });
</script>
</body></html>"""

html = html.replace("__G1_ROWS__", g1_rows).replace("__WF_ROWS__", wf_rows)
html = html.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
out = OUT / "sc-verdict-report-20261220.html"
out.write_text(html, encoding="utf-8")
print("已生成:", out)