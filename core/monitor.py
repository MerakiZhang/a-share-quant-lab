"""通用监测：因子滚动IC衰减 + 组合 vs 池等权熔断（逐组合）。"""
import json
from datetime import datetime

import numpy as np
import pandas as pd

from core import data as D
from core.config import paths
from core.domain.filters import apply_filters, normalize_panel_columns
from core.factors import neutral_rank
from core.schema import load_rule
from core.universe import resolve

IC_WINDOW_MONTHS = 36  # 2026-12-26：24→36（不重叠季末采样下 24 个月仅 8 个点，阈值判定过噪）
IC_WARN, IR_WARN = 0.02, 0.3
UNDERPERFORM_LIMIT = 2


def _filtered_panel(panel, rule):
    """监测口径与生产一致：按规则 filters 过滤面板（2026-12-26 修复：此前未过滤）。"""
    if rule is None or not getattr(rule, "filters", None):
        return panel
    try:
        return apply_filters(normalize_panel_columns(panel), rule.filters, rule.factors)
    except KeyError:
        return panel


def rolling_ic(pool_id, factors, rule=None):
    p = D.panel_path(pool_id)
    if not p.exists():
        return {"status": "no_panel"}
    panel = _filtered_panel(pd.read_parquet(p), rule)
    cutoff = panel["date"].max() - pd.DateOffset(months=IC_WINDOW_MONTHS)
    recent = panel[panel["date"] >= cutoff]
    recent = recent[recent["date"].dt.month.isin((3, 6, 9, 12))]  # 不重叠季末采样（与验证口径一致）
    out = {}
    for f, lb in factors.items():
        if f not in panel.columns:  # 防面板重建缺列导致 run_daily 崩溃（如 lm 面板缺扩展因子列）
            out[f] = {"status": "no_data(面板缺该因子列)"}
            continue
        ics = []
        for t, cs in recent.groupby("date"):
            d = cs[[f, "fwd_ret_3m", "industry"]].dropna(subset=[f, "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x = neutral_rank(d, f, "plain")
            ic = x.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic):
                ics.append(ic)
        if not ics:
            out[f] = {"status": "no_data"}
            continue
        s = pd.Series(ics)
        aligned = s * (-1 if lb else 1)
        ir = float(aligned.mean() / aligned.std()) if aligned.std() > 0 else 0.0
        ok = abs(float(s.mean())) >= IC_WARN and ir >= IR_WARN
        if ok:
            st = "ok"
        elif f.startswith("cash_quality") and float(aligned.mean()) < 0:
            st = "negative"      # 核心因子对齐IC转负 → 停用复盘（规则见 MONITORING.md）
        else:
            st = "warn_decay"
        out[f] = {"ic_mean": round(float(s.mean()), 4), "aligned_mean": round(float(aligned.mean()), 4),
                  "aligned_ir": round(ir, 3), "n_months": len(ics), "status": st}
    return out


def ew_nav(pool_id, start):
    """股票池等权基准：季度再平衡、含分红(hfq)、无成本——与回测"池等权"口径一致。"""
    codes = resolve(pool_id, save=False)["code"].tolist()
    closes = {}
    for c in codes:
        p = D.market_path(c, "hfq")
        if p.exists():
            df = pd.read_parquet(p).rename(columns=str.lower)
            closes[c] = df.set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[px.index >= pd.Timestamp(start)]
    if len(px) < 2:
        return pd.Series(dtype=float)
    # 停牌处理（2027-01-01 审计）：停牌日该股为 NaN，直接 pct_change 会让复牌跳空的
    # 整段收益变成 NaN，再被 fillna(0) 抹成 0——基准会系统性低估。停牌股应按最后价
    # 持有（现实中无法卖出），故先 ffill 再算收益；ffill 不会回填上市前的空缺。
    px = px.ffill()
    ret = px.pct_change().fillna(0.0)
    months = px.index.to_period("M")
    w = pd.Series(0.0, index=px.columns)
    first_valid = px.iloc[0].notna()
    w[first_valid] = 1.0 / max(int(first_valid.sum()), 1)
    nav, val = [], 1.0
    for i, dt in enumerate(px.index):
        r = ret.loc[dt]
        growth = float((w * (1 + r)).sum())
        if growth <= 0:
            growth = 1.0
        val *= growth
        w = w * (1 + r) / growth
        nav.append(val)
        # 季末最后一个交易日后 → 次月首个交易日重置等权
        if i + 1 < len(px) and months[i + 1] != months[i] and months[i + 1].month in (1, 4, 7, 10):
            valid = px.loc[dt].notna()
            w = pd.Series(0.0, index=px.columns)
            w[valid] = 1.0 / max(int(valid.sum()), 1)
    return pd.Series(nav, index=px.index)


def circuit_breaker(pid, pool_id):
    p = paths.current().portfolios / pid / "nav.csv"
    if not p.exists():
        return {"status": "no_paper_history", "consecutive_underperform": 0}
    paper = pd.read_csv(p, parse_dates=["date"]).set_index("date")["nav"]
    if len(paper) < 2:
        return {"status": "insufficient_history", "consecutive_underperform": 0}
    ew = ew_nav(pool_id, paper.index.min().strftime("%Y-%m-%d"))
    common = paper.index.intersection(ew.index)
    if len(common) < 20:
        return {"status": "insufficient_history", "consecutive_underperform": 0}
    p_q = paper.reindex(common).resample("QE").last().pct_change().dropna()
    e_q = ew.reindex(common).resample("QE").last().pct_change().dropna()

    # 丢弃未走完的季度（2027-01-01 审计）：resample("QE") 会把当前未结束的季度
    # 当作完整季度，季中跑 run_daily 时半个季度的跑输就能推进 consec 而提前触发熔断。
    # 完整季度的最后一个交易日距季末不会超过约两周，故以 20 天为界。
    for q in (p_q, e_q):
        if len(q) and (q.index[-1] - common[-1]).days > 20:
            q.drop(q.index[-1], inplace=True)
    diff = (p_q - e_q).dropna()

    # 样本不足必须按**季度点数**判定，而非交易日数：原实现 20 个交易日就放行 "ok"，
    # 但季度超额至少要 2 个季末才有 1 个点——20/40/60 个交易日都只有 0 个点，
    # 会给出毫无证据支撑的 "ok"，而 run_daily 正是靠这个 ok 放行调仓。
    if len(diff) < UNDERPERFORM_LIMIT:
        return {"status": "insufficient_history", "consecutive_underperform": 0,
                "quarterly_excess": {str(k.date()): round(float(v), 4) for k, v in diff.items()}}
    consec = 0
    for v in diff.values:
        consec = consec + 1 if v < 0 else 0
    return {"status": "TRIGGERED_review" if consec >= UNDERPERFORM_LIMIT else "ok",
            "consecutive_underperform": int(consec),
            "quarterly_excess": {str(k.date()): round(float(v), 4) for k, v in diff.items()}}


def run(pdef, cb=None):
    rule = load_rule(pdef.rule)
    factors = {f: (f in rule.lower_better) for f in rule.factors}
    ic = rolling_ic(pdef.pool, factors, rule=rule)
    if cb is None:
        cb = circuit_breaker(pdef.id, pdef.pool)
    warns = [f for f, v in ic.items() if v.get("status") == "warn_decay"]
    negs = [f for f, v in ic.items() if v.get("status") == "negative"]
    if cb["status"] == "TRIGGERED_review":
        action = "熔断：暂停调仓并强制复盘"
    elif negs:
        action = f"核心因子对齐IC转负（{','.join(negs)}）：停用该因子并全面复盘（不自动改权重，人工决策）"
    elif warns:
        action = "降权/剔除衰减因子并复核"
    else:
        action = "正常跟踪"
    status = {"portfolio": pdef.id, "checked_at": datetime.now().isoformat(timespec="seconds"),
              "factor_ic": ic, "circuit_breaker": cb, "warnings": warns,
              "core_negative": negs, "action": action}
    out = paths.current().portfolios / pdef.id / "monitoring.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[监测:{pdef.id}] IC: " + ", ".join(
        f"{f}={v.get('ic_mean', 'n/a')}[{v['status']}]" for f, v in ic.items()) +
        f" | 熔断: {cb['status']} | {status['action']}")
    return status