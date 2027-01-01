"""撮合：涨跌停/停牌判定与差额调仓（含完整成本与成交量参与率约束）。

与回测引擎（akquant rebalance_weights 按 delta_value 下单）同口径——
旧实现"先清仓再全买"会在同一批股票上重复计费约 0.3%/次。

2027-01-01 审计加固：
- 涨停基准做除权除息调整（除息日基准应为除权参考价，而非上一日未复权收盘）
- 卖出侧补跌停/停牌保护（此前只有买入侧挡涨停，跌停股照卖不误）
- 成交量参与率约束（此前配了 volume_limit_pct 却未实现）

安全原则：新增约束在**数据缺失时不得静默阻断全部交易**——停牌靠快照成交额判定
（未提供则不拦），参与率在无成交量数据时放行并告警。
"""
from datetime import date

import pandas as pd

from core import data as D
from core.domain.limits import TICK_EPS, is_limit_up, limit_pct
from core.paper import dividends, state as st, valuation
from core.schema import CostProfile


def _ex_dividend_map():
    """{(代码, 除息日 date): 每股现金分红}，用于涨停基准的除权调整。"""
    p = D.fundamental_path("dividends")
    if not p.exists():
        return {}
    div = pd.read_parquet(p)
    div["代码"] = div["代码"].astype(str)
    div["ex_date"] = pd.to_datetime(div["ex_date"]).dt.date
    return {(c, d): float(v) for c, d, v in zip(div["代码"], div["ex_date"], div["dps"])
            if pd.notna(v) and float(v) > 0}


def _ref_close(code, today_d, ex_map=None):
    """执行日之前最后一根未复权收盘；执行日为除息日时按除权参考价调整。

    除息日的正确涨停基准是除权参考价（prev_close − 每股现金分红），
    而非上一日未复权收盘——否则填权涨停会判不出涨停（2027-01-01 审计）。
    """
    rp = D.market_path(code, "raw")
    if not rp.exists():
        return None
    raw = pd.read_parquet(rp).set_index("日期")["收盘"].sort_index()
    raw = raw[raw.index < pd.Timestamp(today_d)]
    if len(raw) < 1:
        return None
    prev = float(raw.iloc[-1])
    dps = (ex_map or {}).get((code, today_d))
    if dps:
        adj = prev - dps
        if adj > 0:
            return adj
    return prev


def _today_volume(code, today_d):
    """执行日成交量（股）。无当日数据或停牌返回 None。"""
    hp = D.market_path(code, "hfq")
    if not hp.exists():
        return None
    h = pd.read_parquet(hp)
    h["date"] = pd.to_datetime(h["date"])
    h = h[h["date"] == pd.Timestamp(today_d)]
    if len(h) == 0:
        return None
    v = float(h["volume"].iloc[-1])
    return v if v > 0 else None


def limit_up_codes(codes, price_map, today=None, name_map=None):
    """执行日封涨停判定：基准必须是执行日之前的收盘价（除息日按除权参考价）。

    raw 日线若已含执行日当天数据，iloc[-1] 会取到当日收盘，
    导致涨停股永远判不出——必须严格取 today 之前的最后一根。
    """
    today_d = pd.Timestamp(today or date.today()).date()
    ex_map = _ex_dividend_map()
    out = set()
    for c in codes:
        p = price_map.get(c)
        if p is None or pd.isna(p):
            continue
        ref = _ref_close(c, today_d, ex_map)
        if ref is None:
            continue
        # 判定口径统一走 core.domain.limits（date=None = 现行规则）
        if is_limit_up(p, ref, c, name=(name_map or {}).get(c)):
            out.add(c)
    return out


def untradable_codes(codes, price_map, today=None, name_map=None, amount_map=None):
    """返回 (停牌集合, 跌停集合)。

    停牌判定用**快照成交额**（amount_map）：成交额为 0 或缺失视为停牌。
    未提供 amount_map 时不做停牌判定（返回空集）——避免因数据缺失静默阻断交易。
    跌停判定用除权调整后的前收；跌停股卖不掉（买方稀少），但仍可买入。
    """
    today_d = pd.Timestamp(today or date.today()).date()
    ex_map = _ex_dividend_map()
    suspended, limit_down = set(), set()
    for c in codes:
        if amount_map is not None:
            a = amount_map.get(c)
            if a is None or pd.isna(a) or float(a) <= 0:
                suspended.add(c)
                continue
        p = price_map.get(c)
        ref = _ref_close(c, today_d, ex_map)
        if p is None or pd.isna(p) or ref is None:
            continue
        pct = limit_pct(c, None, (name_map or {}).get(c))
        if float(p) <= round(ref * (1 - pct), 2) + TICK_EPS:
            limit_down.add(c)
    return suspended, limit_down


def _cap_shares(shares, code, today_d, cost):
    """按成交量参与率约束截断股数；无成交量数据时放行并告警。"""
    if not cost.volume_limit_pct or cost.volume_limit_pct <= 0:
        return shares
    vol = _today_volume(code, today_d)
    if vol is None:
        print(f"[模拟盘] {code} 无执行日成交量数据，参与率约束放行（本次不截断）", flush=True)
        return shares
    cap = int(vol * cost.volume_limit_pct / cost.lot_size) * cost.lot_size
    if shares > cap:
        print(f"[模拟盘] {code} 受参与率 {cost.volume_limit_pct:.0%} 约束："
              f"{shares} → {cap} 股（当日成交 {vol:,.0f} 股）", flush=True)
        return max(cap, 0)
    return shares


def do_rebalance(pid, state, targets, price_map, cost: CostProfile, today=None,
                 name_map=None, amount_map=None):
    """差额调仓：按目标权重算目标股数，只交易与现有持仓的差额。

    安全守卫（2027-01-01 审计）：目标为空、或目标全部因涨停/缺价无法成交时，
    **不得清仓**——旧实现会把 target_sh 为空当成"目标权重全为 0"，卖出全部持仓
    并消耗当月调仓窗口（错过不补 ⇒ 整季裸现金）。此类情况下跳过本次调仓、
    保留现仓、不写 last_rebalance，留待下个窗口。

    name_map / amount_map 可选：传入后启用 ST 涨停幅度识别与停牌保护。
    """
    today = today or date.today()
    ds = today.isoformat()
    dividends.credit_dividends(state, today)

    if not targets:
        print(f"[模拟盘:{pid}] {ds} 目标为空——跳过调仓（不消耗窗口），保留现仓", flush=True)
        st.save_state(pid, state)   # 分红可能已入账，需落盘
        return state

    universe = set(targets) | set(state["holdings"])
    blocked = limit_up_codes(universe, price_map, today, name_map)
    suspended, limit_down = untradable_codes(universe, price_map, today, name_map, amount_map)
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
        if c in suspended:
            print(f"[模拟盘:{pid}] {c} 停牌——跳过卖出，保留现仓", flush=True)
            continue
        if c in limit_down:
            print(f"[模拟盘:{pid}] {c} 跌停——跳过卖出，保留现仓", flush=True)
            continue
        sell = sh - target_sh.get(c, 0)
        if sell <= 0:
            continue
        sell = _cap_shares(sell, c, today, cost)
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
        if c in suspended:
            print(f"[模拟盘:{pid}] {c} 停牌——跳过买入", flush=True)
            continue
        cur = holdings.get(c, 0)
        buy = tgt - cur
        if buy <= 0:
            continue
        buy = _cap_shares(buy, c, today, cost)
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
