"""实盘筛选编排：池 → 截面（快照/asof）→ 筛选 → 打分 → Top N 目标权重。

规则差异全部来自 RuleDef；base_rule_id 仅用于对旧实现的兼容回归。
筛选条件与研究回测共用 core.domain.filters，杜绝"研究口径 ≠ 生产口径"。
"""
from datetime import datetime

import pandas as pd

from core import data as D
from core.config import paths
from core.domain.filters import apply_filters
from core.domain.pit import latest_report_date
from core.factors import apply_rule_score
from core.schema import ROOT, load_rule
from core.screening.asof import build_asof_cross_section
from core.screening.snapshot import build_snapshot_cross_section
from core.universe import resolve

PV_FACTORS = {"turnover_20d", "reversal_20d", "vol_60d", "size", "amount_20d", "amihud_20d"}


def screen(pool_id, rule_id, base_rule_id=None, write=True, spot_df=None, top_n=None, asof_date=None):
    """spot_df: 可选冻结快照（回归测试用）；top_n: 组合级持仓数覆盖（缺省用规则值）。
    asof_date: 信号数据截止日（如调仓日的上一交易日）——按该日收盘重建截面，
    与回测"月末T出信号、T+1执行"一致，避免同日收盘既做因子输入又做成交价。None=用最新快照。
    """
    rule = load_rule(rule_id)
    n = top_n or rule.top_n
    if spot_df is not None:
        spot, spot_meta = spot_df, {"source": "frozen_fixture", "fetched_at": "fixture"}
    else:
        spot, spot_meta = D.get_spot()
    asof_ts = pd.Timestamp(asof_date).date() if asof_date else None
    rq = latest_report_date(asof_ts) if asof_ts else latest_report_date()
    yjbb = D.get_yjbb(rq)
    uni = resolve(pool_id, save=write)  # 只读调用（write=False）不落盘池快照

    pv_needed = PV_FACTORS & set(rule.factors)
    if asof_ts:
        df = build_asof_cross_section(spot, yjbb, uni, pv_needed, rq, pd.Timestamp(asof_ts))
    else:
        df = build_snapshot_cross_section(spot, yjbb, uni, pv_needed, rq, spot_meta)

    # 与回测共用的筛选口径：pe_range/pb_max/流动性/市值/护栏/因子完整性
    df = apply_filters(df, rule.filters, rule.factors)

    if base_rule_id:  # 兼容旧实现：先按基础规则的因子完整性过滤
        base = load_rule(base_rule_id)
        df = df.dropna(subset=list(base.factors))

    scored = apply_rule_score(df, rule).dropna(subset=["score"])
    scored = scored.sort_values("score", ascending=False).reset_index(drop=True)
    top = scored.head(n)
    targets = {r["代码"]: 1.0 / n for _, r in top.iterrows()}

    if write and len(top):
        out = top[["代码", "name", "industry", "price", "pe", "pb", "cash_quality", "cash_quality_ttm", "score"]].copy()
        out.columns = ["代码", "名称", "行业", "最新价", "PE", "PB", "现金含量", "现金含量TTM", "综合得分"]
        out.insert(0, "排名", range(1, len(out) + 1))
        out = out.round({"最新价": 2, "PE": 1, "PB": 2, "现金含量": 2, "现金含量TTM": 2, "综合得分": 4})
        p = (paths.current().reports
             / f"{pool_id}_{rule_id}_candidates_{datetime.now().strftime('%Y%m%d')}.csv")
        p.parent.mkdir(parents=True, exist_ok=True)
        out.to_csv(p, index=False, encoding="utf-8-sig")
        print(f"[screen:{pool_id}/{rule_id}] 可打分 {len(scored)} -> Top{n}，CSV: {p}", flush=True)
    meta = {"report_q": rq, "spot": spot_meta}
    if asof_ts:
        meta["asof"] = str(asof_ts)
    return {"targets": targets, "top": top, "universe": df, "rule": rule, "meta": meta}
