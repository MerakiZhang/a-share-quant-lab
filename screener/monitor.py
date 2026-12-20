"""监测与熔断：因子 IC 衰减 + 模拟盘相对等权基准的连续跑输检查。

输出 output/monitoring_status.json。规则见 MONITORING.md。
"""
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from v2_config import (
    IC_ROLLING_MONTHS, IC_WARN, IR_WARN, OUTPUT_DIR, RESEARCH_DATA,
    UNDERPERFORM_QUARTERS_LIMIT, WEIGHT_PROFILE, WEIGHT_PROFILES,
)

FACTORS = {"cash_quality": False, "cash_quality_ttm": False, "pb": True, "pe_ttm": True}


def rolling_ic():
    """最近 N 月滚动 IC（3月持有、行业中性），对照达标阈值。"""
    panel = pd.read_parquet(RESEARCH_DATA / "panel.parquet")
    cutoff = panel["date"].max() - pd.DateOffset(months=IC_ROLLING_MONTHS)
    recent = panel[panel["date"] >= cutoff]
    out = {}
    for f, lb in FACTORS.items():
        ics = []
        for t, cs in recent.groupby("date"):
            d = cs[[f, "fwd_ret_3m", "industry"]].dropna(subset=[f, "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x = d[f].rank(pct=True)
            ind = d["industry"].fillna("未知")
            x = x - x.groupby(ind).transform("mean")
            ic = x.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic):
                ics.append(ic)
        if not ics:
            out[f] = {"status": "no_data"}
            continue
        s = pd.Series(ics)
        aligned = s * (-1 if lb else 1)
        ir = float(aligned.mean() / aligned.std()) if aligned.std() > 0 else 0.0
        icm = float(s.mean())
        ok = abs(icm) >= IC_WARN and ir >= IR_WARN
        out[f] = {"ic_mean": round(icm, 4), "aligned_ir": round(ir, 3),
                  "n_months": len(ics), "status": "ok" if ok else "warn_decay"}
    return out


def ew_nav(start="2019-01-01"):
    """股票池等权基准净值（hfq 收盘，季度再平衡，无成本理想化）。"""
    closes = {}
    for p in (RESEARCH_DATA / "hist_hfq_full").glob("*.parquet"):
        df = pd.read_parquet(p)
        closes[p.stem] = df.set_index("date")["close"]
    px = pd.DataFrame(closes).sort_index()
    px = px[px.index >= pd.Timestamp(start)]
    rets = px.pct_change()
    # 季度再平衡：每季首个交易日重置为等权
    ew = rets.mean(axis=1).fillna(0)
    nav = (1 + ew).cumprod()
    return nav


def circuit_breaker():
    """模拟盘（双规格）vs 等权：按季度比较，连续跑输 N 季触发熔断。"""
    out = {}
    for spec in ["v2", "v3"]:
        nav_file = OUTPUT_DIR / f"paper_nav_{spec}.csv"
        if not nav_file.exists():
            nav_file = OUTPUT_DIR / "paper_nav.csv" if spec == "v2" else None
        if nav_file is None or not nav_file.exists():
            out[spec] = {"status": "no_paper_history", "consecutive_underperform": 0}
            continue
        paper = pd.read_csv(nav_file, parse_dates=["date"]).set_index("date")["nav"]
        if len(paper) < 2:
            out[spec] = {"status": "insufficient_history", "consecutive_underperform": 0}
            continue
        ew = ew_nav(start=paper.index.min().strftime("%Y-%m-%d"))
        common = paper.index.intersection(ew.index)
        if len(common) < 20:
            out[spec] = {"status": "insufficient_history", "consecutive_underperform": 0}
            continue
        p_q = paper.reindex(common).resample("QE").last().pct_change().dropna()
        e_q = ew.reindex(common).resample("QE").last().pct_change().dropna()
        diff = (p_q - e_q).dropna()
        consec = 0
        for v in diff.values:
            consec = consec + 1 if v < 0 else 0
        triggered = consec >= UNDERPERFORM_QUARTERS_LIMIT
        out[spec] = {"status": "TRIGGERED_review" if triggered else "ok",
                     "consecutive_underperform": int(consec),
                     "quarterly_excess": {str(k.date()): round(float(v), 4) for k, v in diff.items()}}
    return out


def run():
    ic = rolling_ic()
    cb = circuit_breaker()
    warns = [f for f, v in ic.items() if v.get("status") == "warn_decay"]
    triggered = any(v["status"] == "TRIGGERED_review" for v in cb.values())
    status = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "profile": WEIGHT_PROFILE,
        "rolling_ic_window_months": IC_ROLLING_MONTHS,
        "factor_ic": ic,
        "circuit_breaker": cb,
        "action": ("熔断：暂停策略并复盘" if triggered
                   else "降权/剔除衰减因子并复核" if warns
                   else "正常跟踪"),
        "warnings": warns,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "monitoring_status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[监测] 因子IC(近{IC_ROLLING_MONTHS}月): " +
          ", ".join(f"{f}={v.get('ic_mean', 'n/a')}/IR{v.get('aligned_ir', 'n/a')}[{v['status']}]" for f, v in ic.items()))
    print("[监测] 熔断检查: " + ", ".join(
        f"{s}={v['status']}(连续跑输{v['consecutive_underperform']}季)" for s, v in cb.items()))
    print(f"[监测] 动作建议: {status['action']}")
    return status


if __name__ == "__main__":
    run()