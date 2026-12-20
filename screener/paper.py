"""模拟盘 v2：双规格并行（v2累计口径 / v3 TTM口径），各100万虚拟资金。

纪律升级（批次B5）：
  - 调仓仅在调仓月（1/4/7/10）首个交易日执行；错过窗口告警不补交易
  - 执行日收盘封涨停股自动剔除（用研究端raw收盘+当前价近似）
  - 完整成本：佣金万2.5最低5元、印花税卖出0.05%、过户费0.001%、滑点0.1%
状态 paper_state.json（多组合），净值 output/paper_nav_{spec}.csv
"""
import json
from datetime import date, datetime

import pandas as pd

from v2_config import (
    COMMISSION, MIN_COMMISSION, OUTPUT_DIR, PAPER_CASH, REBALANCE_MONTHS,
    RESEARCH_DATA, SLIPPAGE, STAMP_TAX_SELL, STATE_FILE, TRANSFER_FEE,
)

SPECS = ["v2", "v3"]


def _new_portfolio():
    return {"cash": PAPER_CASH, "holdings": {}, "last_rebalance": None, "trades": [], "nav": []}


def load_state():
    if not STATE_FILE.exists():
        return None
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if "portfolios" not in state:  # 迁移旧单组合状态
        old = {k: state.get(k, _new_portfolio()[k]) for k in _new_portfolio()}
        state = {"created": state.get("created"), "portfolios": {"v2": old, "v3": _new_portfolio()}}
        save_state(state)
    for spec in SPECS:  # 补齐缺失规格
        if spec not in state["portfolios"]:
            state["portfolios"][spec] = _new_portfolio()
    return state


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def init_state():
    state = {"created": datetime.now().isoformat(timespec="seconds"),
             "portfolios": {s: _new_portfolio() for s in SPECS}}
    save_state(state)
    print(f"[模拟盘] 初始化双规格 v2/v3，各 {PAPER_CASH:,.0f} 虚拟资金")
    return state


def trading_calendar():
    p = RESEARCH_DATA / "index_H00300.parquet"
    if not p.exists():
        p = RESEARCH_DATA / "index_000300.parquet"
    idx = pd.read_parquet(p)
    col = "日期" if "日期" in idx.columns else "date"
    return pd.DatetimeIndex(pd.to_datetime(idx[col])).sort_values()


def first_trading_day(year, month):
    cal = trading_calendar()
    days = cal[(cal.year == year) & (cal.month == month)]
    return days[0].date() if len(days) else None


def rebalance_status(state, today=None):
    """返回 (可执行?, 说明)。仅调仓月首个交易日可执行。"""
    today = today or date.today()
    if today.month not in REBALANCE_MONTHS:
        return False, "非调仓月（窗口 1/4/7/10 月首个交易日）"
    ftd = first_trading_day(today.year, today.month)
    key = f"{today.year}-{today.month:02d}"
    done = all(p["last_rebalance"] == key for p in state["portfolios"].values())
    if done:
        return False, "本月已调仓"
    if ftd is not None and today == ftd:
        return True, "调仓窗口（首个交易日）"
    if ftd is not None and today > ftd:
        return False, f"错过窗口（首个交易日 {ftd}）——不补交易，下季执行"
    return False, "等待首个交易日"


def limit_up_codes(codes, price_map):
    """执行日封涨停近似：当前价 >= 昨raw收盘×(1+板块幅度) 取整。"""
    out = set()
    for c in codes:
        p = price_map.get(c)
        rp = RESEARCH_DATA / "hist_raw" / f"{c}.parquet"
        if p is None or not rp.exists():
            continue
        raw = pd.read_parquet(rp).set_index("日期")["收盘"].sort_index()
        if len(raw) < 2:
            continue
        prev = float(raw.iloc[-1])
        if prev <= 0:
            continue
        pct = 0.20 if c.startswith(("30", "68")) else 0.10
        if p >= round(prev * (1 + pct), 2) - 0.001:
            out.add(c)
    return out


def do_rebalance(state, targets_by_spec, price_map, today=None):
    today = today or date.today()
    ds = today.isoformat()
    for spec, targets in targets_by_spec.items():
        pf = state["portfolios"][spec]
        blocked = limit_up_codes(set(targets) | set(pf["holdings"]), price_map)
        targets = {c: w for c, w in targets.items() if c not in blocked}
        trades = []
        for c, sh in list(pf["holdings"].items()):
            p = price_map.get(c)
            if p is None or sh <= 0:
                continue
            proceeds = sh * p * (1 - SLIPPAGE)
            comm = max(proceeds * COMMISSION, MIN_COMMISSION)
            cost = comm + proceeds * STAMP_TAX_SELL + proceeds * TRANSFER_FEE
            pf["cash"] += proceeds - cost
            trades.append({"date": ds, "code": c, "side": "sell", "shares": sh, "price": p, "cost": round(cost, 2)})
            del pf["holdings"][c]
        port = pf["cash"]
        for c, w in targets.items():
            p = price_map.get(c)
            if p is None:
                continue
            sh = int(port * w / (p * (1 + SLIPPAGE)) / 100) * 100
            if sh <= 0:
                continue
            outlay = sh * p * (1 + SLIPPAGE)
            cost = max(outlay * COMMISSION, MIN_COMMISSION) + outlay * TRANSFER_FEE
            if outlay + cost > pf["cash"]:
                sh = int(pf["cash"] / (p * (1 + SLIPPAGE) * (1 + COMMISSION + TRANSFER_FEE)) / 100) * 100
                if sh <= 0:
                    continue
                outlay = sh * p * (1 + SLIPPAGE)
                cost = max(outlay * COMMISSION, MIN_COMMISSION) + outlay * TRANSFER_FEE
            pf["cash"] -= outlay + cost
            pf["holdings"][c] = sh
            trades.append({"date": ds, "code": c, "side": "buy", "shares": sh, "price": p, "cost": round(cost, 2)})
        pf["last_rebalance"] = f"{today.year}-{today.month:02d}"
        pf["trades"].extend(trades)
        print(f"[模拟盘:{spec}] {ds} 调仓 {len(trades)} 笔（涨停剔除 {len(blocked)}），持仓 {len(pf['holdings'])}，现金 {pf['cash']:,.0f}")
    save_state(state)
    return state


def mark_to_market(state, price_map, today=None):
    today = today or date.today()
    ds = today.isoformat()
    navs = {}
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for spec, pf in state["portfolios"].items():
        nav = pf["cash"] + sum(sh * price_map.get(c, 0) for c, sh in pf["holdings"].items())
        if pf["nav"] and pf["nav"][-1]["date"] == ds:
            pf["nav"][-1]["nav"] = round(nav, 2)
        else:
            pf["nav"].append({"date": ds, "nav": round(nav, 2)})
        navs[spec] = nav
        pd.DataFrame(pf["nav"]).to_csv(OUTPUT_DIR / f"paper_nav_{spec}.csv", index=False, encoding="utf-8-sig")
    save_state(state)
    return navs


def status():
    state = load_state()
    if state is None:
        print("[模拟盘] 未初始化")
        return
    ok, msg = rebalance_status(state)
    print(f"[模拟盘] 窗口状态: {msg}")
    for spec, pf in state["portfolios"].items():
        last_nav = pf["nav"][-1]["nav"] if pf["nav"] else PAPER_CASH
        print(f"  {spec}: 最近调仓 {pf['last_rebalance']}｜持仓 {len(pf['holdings'])}｜现金 {pf['cash']:,.0f}｜净值 {last_nav:,.0f}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "init":
        init_state()
    else:
        status()