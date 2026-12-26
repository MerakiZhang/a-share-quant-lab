"""通用模拟盘：N 组合状态机（配置驱动，成本来自 CostProfile）。

纪律：调仓月首个交易日执行（错过不补）；涨停自动剔除；完整成本。
状态 portfolios/{id}/state.json，净值 portfolios/{id}/nav.csv。
"""
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from core import data as D
from core.schema import ROOT, CostProfile, PortfolioDef, load_costs

PORT_DIR = ROOT / "portfolios"
REBALANCE_MONTHS = {1, 4, 7, 10}


def state_path(pid):
    return PORT_DIR / pid / "state.json"


def nav_path(pid):
    return PORT_DIR / pid / "nav.csv"


def load_state(pid):
    p = state_path(pid)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def save_state(pid, state):
    p = state_path(pid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def init_state(pdef: PortfolioDef):
    state = {"id": pdef.id, "pool": pdef.pool, "rule": pdef.rule,
             "created": datetime.now().isoformat(timespec="seconds"),
             "cash": pdef.capital, "holdings": {}, "last_rebalance": None,
             "trades": [], "nav": []}
    save_state(pdef.id, state)
    return state


def trading_calendar():
    """交易日历 = 前瞻交易日历缓存 ∪ 指数日历（H00300/000300）。

    指数日历只到"已更新到的最新交易日"；前瞻日历覆盖全年交易日。
    两源取并集，避免"首个交易日当天指数尚未更新"时窗口判定为空。
    """
    cals = []
    tc = D.get_trade_calendar()
    if tc is not None and len(tc):
        cals.append(pd.DatetimeIndex(pd.to_datetime(tc)))
    for code in ["H00300", "000300"]:
        p = D.index_path(code)
        if p.exists():
            idx = pd.read_parquet(p)
            col = "日期" if "日期" in idx.columns else "date"
            cals.append(pd.DatetimeIndex(pd.to_datetime(idx[col])))
    if not cals:
        raise FileNotFoundError("仓库缺少交易日历（trade_dates/指数）——请先运行 pipelines/update_data.py")
    cal = cals[0]
    for c in cals[1:]:
        cal = cal.union(c)
    return cal.sort_values()


def asof_trading_day(today=None, cal=None):
    """今天所处交易日：周末/节假日回退到最近一个交易日（净值日期不写非交易日）。"""
    today = today or date.today()
    cal = cal if cal is not None else trading_calendar()
    days = cal[cal <= pd.Timestamp(today)]
    return days[-1].date() if len(days) else today


def prev_trading_day(day, cal=None):
    """给定交易日之前最近的交易日（信号日 T-1）：调仓日信号用 T-1 收盘数据，与回测口径一致。"""
    cal = cal if cal is not None else trading_calendar()
    days = cal[cal < pd.Timestamp(day)]
    if len(days):
        return days[-1].date()
    return day if isinstance(day, date) else pd.Timestamp(day).date()


def first_trading_day(year, month, cal=None):
    cal = cal if cal is not None else trading_calendar()
    days = cal[(cal.year == year) & (cal.month == month)]
    return days[0].date() if len(days) else None


def rebalance_status(state, today=None, months=None, cal=None):
    today = today or date.today()
    months = months or REBALANCE_MONTHS
    if today.month not in months:
        win = "每月首个交易日" if len(set(months)) >= 12 else "1/4/7/10 月首个交易日"
        return False, f"非调仓月（窗口：{win}）"
    cal = cal if cal is not None else trading_calendar()
    ftd = first_trading_day(today.year, today.month, cal)
    key = f"{today.year}-{today.month:02d}"
    if state["last_rebalance"] == key:
        return False, "本月已调仓"
    if ftd is None:
        return False, ("无法判定窗口：交易日历未覆盖本月（今日可能非交易日，或指数/日历未更新）"
                       "——若今日为交易日，请先运行 update_data.py 并在收盘后重跑")
    if today == ftd:
        return True, "调仓窗口（首个交易日）"
    if today > ftd:
        return False, f"错过窗口（首个交易日 {ftd}）——不补交易，下次窗口执行"
    return False, "等待首个交易日"


def limit_up_codes(codes, price_map, today=None):
    """执行日封涨停判定：基准必须是执行日之前的收盘价。

    raw 日线若已含执行日当天数据，iloc[-1] 会取到当日收盘，
    导致涨停股永远判不出来——必须严格取 today 之前的最后一根。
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
        prev = float(raw.iloc[-1])
        if prev <= 0:
            continue
        pct = 0.20 if c.startswith(("30", "68")) else 0.10
        if p >= round(prev * (1 + pct), 2) - 0.001:
            out.add(c)
    return out


DIV_TAX = 0.10  # 红利税简化：统一按 10%（与 hfq_tax 口径一致；未区分持股期 20%/10%/0%）


def _infer_since_date(state):
    """旧状态/迁移状态缺 holdings_since 时的推断持有起始日（用于分红资格判断）。"""
    lr = state.get("last_rebalance")
    if lr and len(str(lr)) == 7:
        return f"{lr}-01"
    created = str(state.get("created", ""))[:10]
    return created or date.today().isoformat()


def credit_dividends(state, today=None):
    """持仓除息入账：除息日之前已持有（holdings_since < ex_date）即享派息，按 10% 扣税。

    幂等：以 state["dividends_marked_through"] 记录已处理到的日期。
    修复"模拟盘 NAV 不计分红、熔断基准 hfq 含分红"的口径不对称。
    """
    today_d = today or date.today()
    if not isinstance(today_d, date):
        today_d = pd.Timestamp(today_d).date()
    through = state.get("dividends_marked_through")
    if through == today_d.isoformat():
        return []
    p = D.fundamental_path("dividends")
    holdings = state.get("holdings") or {}
    if not holdings or not p.exists():
        state["dividends_marked_through"] = today_d.isoformat()
        return []
    div = pd.read_parquet(p)
    div["ex_date"] = pd.to_datetime(div["ex_date"])
    div["代码"] = div["代码"].astype(str)
    marked = pd.Timestamp(through) if through else pd.Timestamp("1990-01-01")
    end = pd.Timestamp(today_d)
    since = state.get("holdings_since", {})
    credits = []
    for c, sh in holdings.items():
        # 旧状态缺 holdings_since 时按 last_rebalance/created 推断，而非静默跳过导致永久漏记
        since_s = since.get(c) or _infer_since_date(state)
        rows = div[(div["代码"] == c) & (div["ex_date"] > marked) & (div["ex_date"] <= end)
                   & (div["ex_date"] > pd.Timestamp(since_s))]
        for _, r in rows.iterrows():
            gross = sh * float(r["dps"])
            tax = gross * DIV_TAX
            net = gross - tax
            state["cash"] += net
            credits.append({"date": str(r["ex_date"].date()), "code": c, "dps": float(r["dps"]),
                            "shares": int(sh), "tax": round(tax, 2), "net": round(net, 2)})
    state["dividends_marked_through"] = today_d.isoformat()
    if credits:
        state.setdefault("dividends", []).extend(credits)
    return credits


def do_rebalance(pid, state, targets, price_map, cost: CostProfile, today=None):
    """差额调仓：按目标权重算目标股数，只交易与现有持仓的差额。

    与回测引擎（akquant rebalance_weights 按 delta_value 下单）同口径——
    旧实现"先清仓再全买"会在同一批股票上重复计费约 0.3%/次。
    """
    today = today or date.today()
    ds = today.isoformat()
    credit_dividends(state, today)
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
    _infer = _infer_since_date(state)
    for c in holdings:  # 补齐旧状态缺失的持有起始日（保留真实起始日，不被今天覆盖）
        if not since.get(c):
            since[c] = _infer
    total_value = state["cash"]
    for c, sh in holdings.items():
        p = px(c) or _last_raw_close(c)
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
    save_state(pid, state)
    print(f"[模拟盘:{pid}] {ds} 调仓 {len(trades)} 笔（涨停剔除 {len(blocked)}），持仓 {len(state['holdings'])}，现金 {state['cash']:,.0f}")
    return state


def _last_raw_close(code):
    """停牌/快照缺失时的估值兜底：最近一根未复权收盘。"""
    rp = D.market_path(code, "raw")
    if rp.exists():
        raw = pd.read_parquet(rp).set_index("日期")["收盘"].sort_index()
        if len(raw):
            return float(raw.iloc[-1])
    return None


def mark_to_market(pid, state, price_map, today=None):
    today = today or date.today()
    ds = today.isoformat()
    credit_dividends(state, today)  # 持仓除息入账（幂等）
    nav = state["cash"]
    for c, sh in state["holdings"].items():
        p = price_map.get(c)
        if p is None or pd.isna(p) or p <= 0:
            p = _last_raw_close(c)  # 停牌股/缺价或0价沿用前价，而非计 0
        nav += sh * (p or 0)
    if state["nav"] and state["nav"][-1]["date"] == ds:
        state["nav"][-1]["nav"] = round(nav, 2)
    else:
        state["nav"].append({"date": ds, "nav": round(nav, 2)})
    save_state(pid, state)
    nav_path(pid).parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(state["nav"]).to_csv(nav_path(pid), index=False, encoding="utf-8-sig")
    return nav


def migrate_legacy():
    """旧 screener/paper_state.json 双规格 → 新 portfolios/。幂等。"""
    old = ROOT / "screener" / "paper_state.json"
    if not old.exists():
        return
    legacy = json.loads(old.read_text(encoding="utf-8"))
    mapping = {"v2": "lm_v2_paper", "v3": "lm_v3_paper"}
    for spec, pid in mapping.items():
        if state_path(pid).exists():
            continue
        pf = legacy.get("portfolios", {}).get(spec)
        if pf is None:
            continue
        state = {"id": pid, "pool": "lm300500", "rule": f"lm_value_{spec}",
                 "created": legacy.get("created"), **pf}
        # 迁移状态补齐 holdings_since（旧字段缺失会导致分红永久漏记）
        if state.get("holdings"):
            since = state.setdefault("holdings_since", {})
            for c in state["holdings"]:
                since.setdefault(c, _infer_since_date(state))
        save_state(pid, state)
        if pf.get("nav"):
            nav_path(pid).parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame(pf["nav"]).to_csv(nav_path(pid), index=False, encoding="utf-8-sig")
        print(f"[迁移] {spec} -> {pid}")