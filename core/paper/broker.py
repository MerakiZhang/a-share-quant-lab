"""撮合：涨停判定与差额调仓（含完整成本）。

与回测引擎（akquant rebalance_weights 按 delta_value 下单）同口径——
旧实现"先清仓再全买"会在同一批股票上重复计费约 0.3%/次。
"""
from datetime import date

import pandas as pd

from core import data as D
from core.domain.limits import is_limit_up
from core.paper import dividends, state as st, valuation
from core.schema import CostProfile


def limit_up_codes(codes, price_map, today=None):
    """执行日封涨停判定：基准必须是执行日之前的收盘价。

    raw 日线若已含执行日当天数据，iloc[-1] 会取到当日收盘，
    导致涨停股永远判不出——必须严格取 today 之前的最后一根。
    """
    today = pd.Timestamp(today or date.today())
    out = set()
    for c in codes:
        p = price_map.get(c)
        rp = D.market_path(c, "raw")
        if p is None or not rp.exists():
            continue
        raw = pd.read_parquet(rp).set_index("日期")["收盘"].sort_index()
        raw = raw[raw.index < today]
        if len(raw) < 1:
            continue
        # 判定口径统一走 core.domain.limits（date=None = 现行规则）
        if is_limit_up(p, float(raw.iloc[-1]), c):
            out.add(c)
    return out


def do_rebalance(pid, state, targets, price_map, cost: CostProfile, today=None):
    """差额调仓：按目标权重算目标股数，只交易与现有持仓的差额。

    安全守卫（2027-01-01 审计）：目标为空、或目标全部因涨停/缺价无法成交时，
    **不得清仓**——旧实现会把 target_sh 为空当成"目标权重全为 0"，卖出全部持仓
    并消耗当月调仓窗口（错过不补 ⇒ 整季裸现金）。此类情况下跳过本次调仓、
    保留现仓、不写 last_rebalance，留待下个窗口。
    """
    today = today or date.today()
    ds = today.isoformat()
    dividends.credit_dividends(state, today)

    if not targets:
        print(f"[模拟盘:{pid}] {ds} 目标为空——跳过调仓（不消耗窗口），保留现仓", flush=True)
        st.save_state(pid, state)   # 分红可能已入账，需落盘
        return state

    blocked = limit_up_codes(set(targets) | set(state["holdings"]), price_map, today)
    # 涨停处理：新买入目标若涨停→剔除不买；但"已持有且仍在目标里"的涨停股应维持现仓
    # （既不卖也不加），否则会把核心持仓在涨停日被全额卖出（2026-12-26 审计修复）
    held_blocked_targets = {c for c in blocked if c in targets and c in state["holdings"]}
    targets = {c: w for c, w in targets.items() if c not in blocked}

    def px(c):
        p = price_map.get(c)
        if p is None or pd.isna(p) or p <= 0:
            return None
        return float(p)

    holdings = state["holdings"]
    prev_codes = set(holdings)
    since = state.setdefault("holdings_since", {})
    _infer = dividends.infer_since_date(state)
    for c in holdings:  # 补齐旧状态缺失的持有起始日（保留真实起始日，不被今天覆盖）
        if not since.get(c):
            since[c] = _infer
    total_value = state["cash"]
    for c, sh in holdings.items():
        p = px(c) or valuation.last_raw_close(c)
        total_value += sh * (p or 0)

    target_sh = {}
    for c, w in targets.items():
        p = px(c)
        if p is None:
            continue
        # 目标股数按最近整手取整（round 而非 floor）：避免每个调仓日因费用损耗向下取整
        # 而莫名卖出 1 手（同目标重复调仓应 0 交易）
        lots = total_value * w / (p * (1 + cost.slippage)) / cost.lot_size
        target_sh[c] = int(lots + 0.5) * cost.lot_size
    for c in held_blocked_targets:  # 已持有的涨停目标：维持现有股数不动
        if c in holdings:
            target_sh[c] = holdings[c]

    # 守卫：目标全部无法成交（全部涨停剔除 / 全部缺价）→ 跳过，不清仓、不消耗窗口
    if not target_sh:
        print(f"[模拟盘:{pid}] {ds} 目标全部无法成交（涨停剔除 {len(blocked)} 只）"
              f"——跳过调仓（不消耗窗口），保留现仓", flush=True)
        st.save_state(pid, state)
        return state

    trades = []
    # 卖出：不在目标 或 超出目标部分（目标=0 时全部卖出）
    for c, sh in list(holdings.items()):
        p = px(c)
        if p is None:
            continue  # 缺价无法交易，保留原持仓
        sell = sh - target_sh.get(c, 0)
        if sell <= 0:
            continue
        proceeds = sell * p * (1 - cost.slippage)
        comm = max(proceeds * cost.commission, cost.min_commission)
        cst = comm + proceeds * cost.stamp_tax_sell + proceeds * cost.transfer_fee
        state["cash"] += proceeds - cst
        holdings[c] = sh - sell
        if holdings[c] <= 0:
            del holdings[c]
        trades.append({"date": ds, "code": c, "side": "sell", "shares": int(sell), "price": p, "cost": round(cst, 2)})
    # 买入：目标 - 现有 的差额
    for c, tgt in target_sh.items():
        p = px(c)
        if p is None:
            continue
        cur = holdings.get(c, 0)
        buy = tgt - cur
        if buy <= 0:
            continue
        outlay = buy * p * (1 + cost.slippage)
        cst = max(outlay * cost.commission, cost.min_commission) + outlay * cost.transfer_fee
        if outlay + cst > state["cash"]:
            buy = int(state["cash"] / (p * (1 + cost.slippage) * (1 + cost.commission + cost.transfer_fee)) / cost.lot_size) * cost.lot_size
            outlay = buy * p * (1 + cost.slippage)
            cst = (max(outlay * cost.commission, cost.min_commission) + outlay * cost.transfer_fee) if buy > 0 else 0.0
            # 最低佣金可能让重算后仍超现金：逐手减仓直到买得起（防负现金）
            while buy > 0 and outlay + cst > state["cash"]:
                buy -= cost.lot_size
                if buy <= 0:
                    break
                outlay = buy * p * (1 + cost.slippage)
                cst = max(outlay * cost.commission, cost.min_commission) + outlay * cost.transfer_fee
            if buy <= 0:
                continue
        state["cash"] -= outlay + cst
        holdings[c] = cur + buy
        trades.append({"date": ds, "code": c, "side": "buy", "shares": int(buy), "price": p, "cost": round(cst, 2)})

    for c in list(since):
        if c not in holdings:
            del since[c]
    for c in holdings:
        if c not in prev_codes:  # 新买入的股票自今日起持有
            since[c] = ds
    if trades:
        state["trades"].extend(trades)
    state["last_rebalance"] = f"{today.year}-{today.month:02d}"
    st.save_state(pid, state)
    print(f"[模拟盘:{pid}] {ds} 调仓 {len(trades)} 笔（涨停剔除 {len(blocked)}），"
          f"持仓 {len(state['holdings'])}，现金 {state['cash']:,.0f}")
    return state
