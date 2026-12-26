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
    for code in ["H00300", "000300"]:
        p = D.index_path(code)
        if p.exists():
            idx = pd.read_parquet(p)
            col = "日期" if "日期" in idx.columns else "date"
            return pd.DatetimeIndex(pd.to_datetime(idx[col])).sort_values()
    raise FileNotFoundError("仓库缺少指数日历（H00300/000300）")


def first_trading_day(year, month):
    cal = trading_calendar()
    days = cal[(cal.year == year) & (cal.month == month)]
    return days[0].date() if len(days) else None


def rebalance_status(state, today=None, months=None):
    today = today or date.today()
    months = months or REBALANCE_MONTHS
    if today.month not in months:
        return False, "非调仓月（窗口 1/4/7/10 月首个交易日）"
    ftd = first_trading_day(today.year, today.month)
    key = f"{today.year}-{today.month:02d}"
    if state["last_rebalance"] == key:
        return False, "本月已调仓"
    if ftd is not None and today == ftd:
        return True, "调仓窗口（首个交易日）"
    if ftd is not None and today > ftd:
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


def do_rebalance(pid, state, targets, price_map, cost: CostProfile, today=None):
    today = today or date.today()
    ds = today.isoformat()
    blocked = limit_up_codes(set(targets) | set(state["holdings"]), price_map, today)
    targets = {c: w for c, w in targets.items() if c not in blocked}
    trades = []
    for c, sh in list(state["holdings"].items()):
        p = price_map.get(c)
        if p is None or sh <= 0:
            continue
        proceeds = sh * p * (1 - cost.slippage)
        comm = max(proceeds * cost.commission, cost.min_commission)
        cst = comm + proceeds * cost.stamp_tax_sell + proceeds * cost.transfer_fee
        state["cash"] += proceeds - cst
        trades.append({"date": ds, "code": c, "side": "sell", "shares": sh, "price": p, "cost": round(cst, 2)})
        del state["holdings"][c]
    port = state["cash"]
    for c, w in targets.items():
        p = price_map.get(c)
        if p is None:
            continue
        sh = int(port * w / (p * (1 + cost.slippage)) / cost.lot_size) * cost.lot_size
        if sh <= 0:
            continue
        outlay = sh * p * (1 + cost.slippage)
        cst = max(outlay * cost.commission, cost.min_commission) + outlay * cost.transfer_fee
        if outlay + cst > state["cash"]:
            sh = int(state["cash"] / (p * (1 + cost.slippage) * (1 + cost.commission + cost.transfer_fee)) / cost.lot_size) * cost.lot_size
            if sh <= 0:
                continue
            outlay = sh * p * (1 + cost.slippage)
            cst = max(outlay * cost.commission, cost.min_commission) + outlay * cost.transfer_fee
        state["cash"] -= outlay + cst
        state["holdings"][c] = sh
        trades.append({"date": ds, "code": c, "side": "buy", "shares": sh, "price": p, "cost": round(cst, 2)})
    state["last_rebalance"] = f"{today.year}-{today.month:02d}"
    state["trades"].extend(trades)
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
    nav = state["cash"]
    for c, sh in state["holdings"].items():
        p = price_map.get(c)
        if p is None or pd.isna(p):
            p = _last_raw_close(c)  # 停牌股沿用前价，而非计 0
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
        save_state(pid, state)
        if pf.get("nav"):
            nav_path(pid).parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame(pf["nav"]).to_csv(nav_path(pid), index=False, encoding="utf-8-sig")
        print(f"[迁移] {spec} -> {pid}")