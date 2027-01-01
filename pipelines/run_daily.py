"""通用日常编排：对 config/portfolios.yaml 全部组合执行 筛选→调仓(窗口内)→净值→监测。

用法：python pipelines/run_daily.py [--portfolio ID]

纪律（代码强制）：
- 调仓只在调仓月首个交易日执行，错过不补
- 启动先刷新 000300 指数 + 前瞻交易日历，保证"首个交易日当天"窗口可判定
- 快照强制刷新（不复用 12h 缓存，避免用隔夜/早盘价成交）
- 熔断（连续 2 季跑输池等权）→ 暂停本次调仓，仅记录净值与监测，待人工复盘
- 非交易日回退到最近交易日记录净值（净值日期不写周末/节假日）
"""
import argparse
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D, monitor as M, paper as P  # noqa: E402
from core.schema import load_costs, load_portfolios, load_rule  # noqa: E402
from pipelines.screen import screen  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--portfolio", default=None)
    args = ap.parse_args()

    # 0. 窗口判定依赖的日历源：000300（新浪当日即有）+ 前瞻交易日历缓存
    try:
        D.update_index("000300")
    except Exception as e:
        print(f"[日历] 000300 指数刷新失败（{type(e).__name__}），沿用本地日历", flush=True)
    try:
        D.update_trade_calendar()
    except Exception as e:
        print(f"[日历] 交易日历刷新失败（{type(e).__name__}），沿用本地缓存", flush=True)

    P.migrate_legacy()
    pdefs = load_portfolios()
    if args.portfolio:
        pdefs = [p for p in pdefs if p.id == args.portfolio]
        if not pdefs:
            ids = [p.id for p in load_portfolios()]
            print(f"[参数] 未找到组合 {args.portfolio}；当前组合: {ids}", flush=True)
            return

    today = P.asof_trading_day()
    is_live_day = (today == date.today())  # 仅当"今天本身是交易日"才允许调仓（周末/节假日只看净值）
    if today != date.today() and date.today().weekday() < 5:
        print(f"[日历] 今日（{date.today()}）尚未确认为交易日（或指数未更新）——按最近交易日 {today} 处理；"
              f"若今日为交易日请在收盘后重跑", flush=True)

    spot, spot_meta = D.get_spot(force=True)  # 调仓日必须拿最新快照，不用 12h 缓存
    price_map = dict(zip(spot["代码"].astype(str), pd.to_numeric(spot["最新价"], errors="coerce")))
    # 名称用于 ST 涨停幅度识别（5%），成交额用于停牌判定（0 或缺失 = 停牌）
    name_map = dict(zip(spot["代码"].astype(str), spot["名称"].astype(str)))
    amount_map = dict(zip(spot["代码"].astype(str), pd.to_numeric(spot["成交额"], errors="coerce")))
    # 快照是否为今日抓取：强制刷新失败时 get_spot 会回退旧缓存（并打印告警），
    # 此时调仓会用隔夜/更早的价格撮合（2027-01-01 审计）——必须放弃本次调仓。
    fetched = str(spot_meta.get("fetched_at", ""))[:10]
    spot_is_today = (fetched == date.today().isoformat())
    if not spot_is_today:
        print(f"[快照] 今日未取到新快照（fetched_at={fetched or '未知'}）"
              f"——本次只更新净值与监测，不调仓；请恢复网络后重跑", flush=True)
    cache = {}
    for pdef in pdefs:
        print(f"\n==== {pdef.id} ({pdef.pool} × {pdef.rule}) ====")
        state = P.load_state(pdef.id) or P.init_state(pdef)
        months = set(range(1, 13)) if pdef.rebalance == "monthly" else None
        ok, msg = P.rebalance_status(state, today, months=months)
        if ok and not is_live_day:
            ok = False  # 非交易日（周末/节假日）即使对应上一交易日是窗口，也不得补调仓
            msg += "｜非交易日运行：只更新净值，不调仓"
        if ok and not spot_is_today:
            ok = False
            msg += "｜快照非今日：不调仓"
        print(f"[窗口] {today} {msg}")
        cb = M.circuit_breaker(pdef.id, pdef.pool)  # 只算一次：熔断闸门与监测共用
        if ok:
            if cb.get("status") == "TRIGGERED_review":
                print(f"[熔断] 连续 {cb['consecutive_underperform']} 季跑输池等权 → 暂停本次调仓，"
                      f"强制复盘（规则见 MONITORING.md）", flush=True)
                ok = False
            else:
                now = datetime.now()
                if now.weekday() < 5 and now.hour < 15:
                    print("[提示] 调仓日建议 15:00 收盘后运行——当前快照可能为盘中价，与收盘口径有偏差", flush=True)
        # 调仓窗口：信号用 T-1 收盘（与回测"月末T出信号、次日执行"一致，同日收盘不作因子输入）；
        # 非窗口预览：用最近交易日收盘数据
        sig_day = P.prev_trading_day(today) if ok else today
        key = (pdef.pool, pdef.rule, pdef.base_rule, pdef.top_n, sig_day)
        if key not in cache:
            print(f"[信号] 基于 {sig_day} 收盘数据计算", flush=True)
            cache[key] = screen(pdef.pool, pdef.rule, pdef.base_rule or None,
                                top_n=pdef.top_n or None, asof_date=sig_day)
        out = cache[key]
        if ok:
            if not out["targets"]:
                # 空信号多为数据问题（因子列缺失/财报过期）而非"该清仓"——
                # do_rebalance 内部也会守卫，这里提前拦截并给出可观测告警。
                print(f"[调仓] {pdef.id} 信号为空（可打分 0 只）——跳过调仓，不消耗窗口", flush=True)
            else:
                cost = load_costs(load_rule(pdef.rule).costs)
                P.do_rebalance(pdef.id, state, out["targets"], price_map, cost, today,
                               name_map=name_map, amount_map=amount_map)
        nav = P.mark_to_market(pdef.id, state, price_map, today)
        print(f"[净值] {nav:,.0f}")
        M.run(pdef, cb=cb)


if __name__ == "__main__":
    main()
