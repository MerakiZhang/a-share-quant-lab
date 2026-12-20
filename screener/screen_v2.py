"""筛选器 v2：修订权重 + 行业中性化 + 限定股票池 + 季度调仓口径。

输出：候选池 CSV + HTML 报告（含与模拟盘持仓的变动清单）。
运行：python screen_v2.py （或被 run_v2.py 调用）
"""
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from data_layer import get_spot, get_yjbb
from v2_config import (
    FILTERS, OUTPUT_DIR, POOL_FILE, REBALANCE_MONTHS, STATE_FILE,
    TOP_N, WEIGHT_PROFILE, WEIGHT_PROFILES,
)


def latest_report_date(today=None):
    """按法定披露截止日取最近可用财报期（PIT）。"""
    today = today or date.today()
    y, m = today.year, today.month
    cands = []
    for yy in (y - 1, y):
        for mm, dd, avail_m, avail_y in [(3, 31, 5, yy), (6, 30, 9, yy), (9, 30, 11, yy), (12, 31, 5, yy + 1)]:
            if (avail_y, avail_m) <= (y, m):
                cands.append((f"{yy}{mm:02d}{dd}", (avail_y, avail_m)))
    return max(cands, key=lambda x: (x[1], x[0]))[0]


def next_rebalance(today=None):
    today = today or date.today()
    y, m = today.year, today.month
    for _ in range(12):
        m += 1
        if m > 12:
            m, y = 1, y + 1
        if m in REBALANCE_MONTHS:
            return f"{y}-{m:02d}", f"{y}-{m:02d} 首个交易日"
    return None, None


def neutral_scores(cs, weights):
    scores = pd.Series(0.0, index=cs.index)
    for f, (w, lb) in weights.items():
        x = cs[f].rank(pct=True)
        ind = cs["industry"].fillna("未知")
        x = x - x.groupby(ind).transform("mean")
        scores += w * (-x if lb else x)
    return scores


def run():
    spot, spot_meta = get_spot()
    rq = latest_report_date()
    yjbb, yjbb_meta = get_yjbb(rq)
    pool = pd.read_parquet(POOL_FILE)
    pool_codes = set(pool["code"].astype(str))

    s = spot.copy()
    y = yjbb.copy()
    s["代码"] = s["代码"].astype(str)
    y["股票代码"] = y["股票代码"].astype(str)
    df = s.merge(y, left_on="代码", right_on="股票代码", how="inner")
    df = df[df["代码"].isin(pool_codes)]
    df = df.rename(columns={
        "股票简称": "name", "最新价": "price", "成交额": "amount",
        "总市值": "market_cap", "市盈率-动态": "pe", "市净率": "pb",
        "每股收益": "eps", "每股经营现金流量": "ocf_ps", "所处行业": "industry",
    })
    df["cash_quality"] = df["ocf_ps"] / df["eps"].where(df["eps"] > 0)
    # TTM 现金含量（v3 规格用）：取研究面板最新期（与当前可用财报期一致）
    try:
        panel = pd.read_parquet(POOL_FILE.parent / "panel.parquet")
        latest = panel[panel["date"] == panel["date"].max()][["code", "cash_quality_ttm"]]
        df = df.merge(latest, left_on="代码", right_on="code", how="left").drop(columns=["code"])
    except FileNotFoundError:
        df["cash_quality_ttm"] = float("nan")

    f = FILTERS
    funnel = [("股票池（300+500成分）", len(df))]
    if f["exclude_st"]:
        df = df[~df["name"].str.contains("ST|退", na=False)]
        funnel.append(("剔除ST/退市风险", len(df)))
    df = df[df["price"].notna() & (df["amount"] >= f["min_amount"])]
    funnel.append(("流动性达标", len(df)))
    df = df[df["market_cap"] >= f["min_market_cap"]]
    funnel.append(("市值>=30亿", len(df)))
    lo, hi = f["pe_range"]
    df = df[df["pe"].notna() & (df["pe"] > lo) & (df["pe"] <= hi)
            & df["pb"].notna() & (df["pb"] > 0) & (df["pb"] <= f["pb_max"])]
    funnel.append(("估值区间", len(df)))
    weights = WEIGHT_PROFILES[WEIGHT_PROFILE]
    df = df.dropna(subset=list(weights))
    funnel.append(("因子完整", len(df)))

    df = df.assign(score=neutral_scores(df, weights))
    df = df.sort_values("score", ascending=False).reset_index(drop=True)
    top = df.head(TOP_N).copy()
    targets = {r["代码"]: 1.0 / TOP_N for _, r in top.iterrows()}

    # 与模拟盘持仓对比
    changes = {"new": [], "dropped": [], "kept": []}
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        held = set(state.get("holdings", {}).keys())
        tgt = set(targets)
        changes["new"] = sorted(tgt - held)
        changes["dropped"] = sorted(held - tgt)
        changes["kept"] = sorted(tgt & held)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y%m%d")
    export = top[["代码", "name", "industry", "price", "pe", "pb", "cash_quality", "score"]].copy()
    export.columns = ["代码", "名称", "行业", "最新价", "PE", "PB", "现金含量", "综合得分"]
    export.insert(0, "排名", range(1, len(export) + 1))
    export = export.round({"最新价": 2, "PE": 1, "PB": 2, "现金含量": 2, "综合得分": 4})
    csv_path = OUTPUT_DIR / f"v2_candidates_{today}.csv"
    export.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df_export = df[["代码", "name", "industry", "price", "pe", "pb", "cash_quality", "score"]]
    df_export.to_csv(OUTPUT_DIR / f"v2_universe_{today}.csv", index=False, encoding="utf-8-sig")

    sig_month, exec_desc = next_rebalance()
    meta = {
        "spot_source": spot_meta["source"], "spot_time": spot_meta["fetched_at"],
        "report_q": rq, "yjbb_time": yjbb_meta["fetched_at"],
        "profile": WEIGHT_PROFILE, "funnel": funnel,
        "next_signal_month": sig_month, "next_exec": exec_desc,
    }
    html_path = OUTPUT_DIR / f"v2_report_{today}.html"
    html_path.write_text(render_html(export, df, changes, meta), encoding="utf-8")
    print(f"[v2] 候选池 {len(df)} 只 -> Top{TOP_N}；CSV: {csv_path}")
    print(f"[v2] 报告: {html_path}")
    return {"targets": targets, "top": export, "meta": meta, "csv": str(csv_path), "html": str(html_path),
            "universe": df}


def render_html(export, universe, changes, meta):
    weights = WEIGHT_PROFILES[meta["profile"]]
    wdesc = " + ".join(f"{ {'cash_quality':'现金含量','pb':'低PB','pe':'低PE'}[f] } {int(w*100)}%" for f, (w, _) in weights.items())
    rows = []
    max_score = float(export["综合得分"].max())
    for _, r in export.iterrows():
        bar_w = max(2, int(r["综合得分"] / max_score * 100))
        rows.append(
            f"<tr><td>{r['排名']}</td><td>{r['代码']}</td><td>{r['名称']}</td><td>{r['行业']}</td>"
            f"<td>{r['最新价']}</td><td>{r['PE']}</td><td>{r['PB']}</td><td>{r['现金含量']}</td>"
            f"<td><div class='bar' style='width:{bar_w}%'></div>{r['综合得分']:.4f}</td></tr>"
        )
    ind_counts = export["行业"].value_counts()
    ind_rows = "".join(f"<tr><td>{k}</td><td>{v}</td><td>{v/len(export)*100:.0f}%</td></tr>" for k, v in ind_counts.items())
    funnel_rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in meta["funnel"])
    chg = (f"新增 {len(changes['new'])} 只：{'、'.join(changes['new']) or '无'}<br>"
           f"剔除 {len(changes['dropped'])} 只：{'、'.join(changes['dropped']) or '无'}<br>"
           f"保留 {len(changes['kept'])} 只") if (changes["new"] or changes["dropped"] or changes["kept"]) else "模拟盘尚未建仓（首期调仓在建仓日执行）"
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>选股候选池报告 v2（{datetime.now().strftime('%Y-%m-%d')}）</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#222;margin:0;padding:24px;line-height:1.65}}
.wrap{{max-width:1000px;margin:0 auto}}
h1{{font-size:21px;font-weight:600;margin:0 0 4px}}
h2{{font-size:16px;font-weight:600;margin:28px 0 10px;border-left:4px solid #378ADD;padding-left:10px}}
.meta{{color:#777;font-size:13px;margin-bottom:18px}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;margin-bottom:14px}}
table{{width:100%;border-collapse:collapse;font-size:13px;background:#fff}}
th,td{{border:1px solid #e5e7eb;padding:6px 9px;text-align:center}}
th{{background:#f0f4f8;font-weight:600}}
.bar{{display:inline-block;height:9px;background:#c0392b;border-radius:2px;margin-right:6px;vertical-align:middle}}
.note{{font-size:12px;color:#888;margin-top:8px}}
.footer{{font-size:12px;color:#888;margin-top:26px;border-top:1px solid #e5e7eb;padding-top:12px}}
</style></head><body><div class="wrap">
<h1>选股候选池报告 v2</h1>
<div class="meta">权重：{wdesc}（行业中性化）｜ 股票池：沪深300+中证500 成分 ｜ 生成：{datetime.now().strftime('%Y-%m-%d %H:%M')}<br>
行情：{meta['spot_source']}，{meta['spot_time']} ｜ 财报期：{meta['report_q']}（PIT 法定披露日对齐）</div>
<div class="card"><b>调仓纪律：</b>季度末（3/6/9/12月末）出信号，次月首个交易日执行。下一信号月 <b>{meta['next_signal_month']}</b>，执行：{meta['next_exec']}。<br>
本报告为下一期调仓的<b>预览</b>（财务数据与正式信号一致，价格以执行日为准）。非调仓窗口不交易。</div>
<h2>一、Top {len(export)} 候选</h2>
<div class="card"><table>
<tr><th>排名</th><th>代码</th><th>名称</th><th>行业</th><th>最新价</th><th>PE</th><th>PB</th><th>现金含量</th><th>综合得分</th></tr>
{''.join(rows)}
</table></div>
<h2>二、行业分布</h2>
<div class="card"><table><tr><th>行业</th><th>只数</th><th>占比</th></tr>{ind_rows}</table>
<div class="note">行业过度集中（单一行业&gt;40%）时注意风格风险；本策略天然偏深度价值（银行/能源/公用事业等）。</div></div>
<h2>三、与模拟盘持仓变动</h2>
<div class="card">{chg}</div>
<h2>四、过滤漏斗</h2>
<div class="card"><table><tr><th>阶段</th><th>剩余</th></tr>{funnel_rows}</table></div>
<div class="footer">数据来源：akshare（行情快照 + 季度业绩报表 + 中证指数成分股），取数时间见页首。候选池为研究输出，非买入指令；正式调仓仅在季度窗口执行。<br><br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。</div>
</div></body></html>"""


if __name__ == "__main__":
    run()