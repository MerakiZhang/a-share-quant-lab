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
from core.schema import load_rule
from core.screening.asof import build_asof_cross_section
from core.screening.snapshot import build_snapshot_cross_section
from core.universe import resolve

PV_FACTORS = {"turnover_20d", "reversal_20d", "vol_60d", "size", "amount_20d", "amihud_20d"}


def _universe_for(pool_id, asof_ts, save):
    """asof 模式优先用**信号日当时**的池快照（2027-01-01 审计）。

    旧实现无论 asof 与否都用 `resolve()` 的今日池：用历史日期回测时，已退市/已 ST
    的股票不会出现在历史截面（幸存者偏差），且信号日的池边界与当时实际不同。
    现按「不晚于 asof 的最近一份快照」取；无快照时回退今日池并明示。
    """
    if asof_ts:
        d = paths.current().data / "universe" / pool_id
        cands = sorted(f for f in d.glob("*.parquet") if f.stem <= asof_ts.isoformat())
        if cands:
            snap = pd.read_parquet(cands[-1])
            if "code" in snap.columns:
                print(f"[screen:{pool_id}] asof {asof_ts} 使用历史池快照 "
                      f"{cands[-1].stem}（{len(snap)} 只）", flush=True)
                # 仍须保存当日池快照（universe-resolution 规格要求按日存档），
                # 只是不拿它做信号——否则历史池快照会越来越旧、存档断档。
                if save:
                    resolve(pool_id, save=True)
                return snap
        print(f"[screen:{pool_id}] asof {asof_ts} 无历史池快照，回退今日池"
              f"（存在幸存者偏差）", flush=True)
        return resolve(pool_id, save=False)
    return resolve(pool_id, save=save)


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
    uni = _universe_for(pool_id, asof_ts, save=write)  # 只读调用（write=False）不落盘池快照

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
    # 候选不足 n 只时不产出目标（2027-01-01 审计）：旧实现按 1/n 分配给不足 n 只，
    # 权重合计 < 1、剩余资金静默闲置；回测侧 core/pipeline/backtest.py 是
    # `if len(d) < n: continue`（整期不调仓）。两侧口径统一为"不足即不调仓"。
    if len(top) < n:
        print(f"[screen:{pool_id}/{rule_id}] 可打分 {len(scored)} 只 < 目标 {n} 只"
              f"——不产出目标（与回测口径一致，避免半仓）", flush=True)
        targets = {}
    else:
        targets = {r["代码"]: 1.0 / n for _, r in top.iterrows()}

    if write and targets:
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
