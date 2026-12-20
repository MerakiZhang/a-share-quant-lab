"""通用监测：因子滚动IC衰减 + 组合 vs 池等权熔断（逐组合）。"""
import json
from datetime import datetime

import numpy as np
import pandas as pd

from core import data as D
from core.factors import neutral_rank
from core.schema import ROOT, load_rule

IC_WINDOW_MONTHS = 24
IC_WARN, IR_WARN = 0.02, 0.3
UNDERPERFORM_LIMIT = 2


def rolling_ic(pool_id, factors):
    p = D.panel_path(pool_id)
    if not p.exists():
        return {"status": "no_panel"}
    panel = pd.read_parquet(p)
    cutoff = panel["date"].max() - pd.DateOffset(months=IC_WINDOW_MONTHS)
    recent = panel[panel["date"] >= cutoff]
    out = {}
    for f, lb in factors.items():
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
        out[f] = {"ic_mean": round(float(s.mean()), 4), "aligned_ir": round(ir, 3),
                  "n_months": len(ics), "status": "ok" if ok else "warn_decay"}
    return out


def ew_nav(pool_id, start):
    from pipelines.universe import resolve
    codes = resolve(pool_id, save=False)["code"].tolist()
    closes = {}
    for c in codes:
        p = D.market_path(c, "hfq")
        if p.exists():
            df = pd.read_parquet(p).rename(columns=str.lower)
            closes[c] = df.set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[px.index >= pd.Timestamp(start)]
    ew = px.pct_change().mean(axis=1).fillna(0)
    return (1 + ew).cumprod()


def circuit_breaker(pid, pool_id):
    p = ROOT / "portfolios" / pid / "nav.csv"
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
    diff = (p_q - e_q).dropna()
    consec = 0
    for v in diff.values:
        consec = consec + 1 if v < 0 else 0
    return {"status": "TRIGGERED_review" if consec >= UNDERPERFORM_LIMIT else "ok",
            "consecutive_underperform": int(consec),
            "quarterly_excess": {str(k.date()): round(float(v), 4) for k, v in diff.items()}}


def run(pdef):
    rule = load_rule(pdef.rule)
    factors = {f: (f in rule.lower_better) for f in rule.factors}
    ic = rolling_ic(pdef.pool, factors)
    cb = circuit_breaker(pdef.id, pdef.pool)
    warns = [f for f, v in ic.items() if v.get("status") == "warn_decay"]
    status = {"portfolio": pdef.id, "checked_at": datetime.now().isoformat(timespec="seconds"),
              "factor_ic": ic, "circuit_breaker": cb, "warnings": warns,
              "action": ("熔断：暂停并复盘" if cb["status"] == "TRIGGERED_review"
                         else "降权/剔除衰减因子并复核" if warns else "正常跟踪")}
    out = ROOT / "portfolios" / pdef.id / "monitoring.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[监测:{pdef.id}] IC: " + ", ".join(
        f"{f}={v.get('ic_mean', 'n/a')}[{v['status']}]" for f, v in ic.items()) +
        f" | 熔断: {cb['status']} | {status['action']}")
    return status