"""估值：逐日净值与停牌兜底。

停牌/快照缺价或 0 价时沿用最近一根未复权收盘价，不得计为 0。
"""
from datetime import date

import pandas as pd

from core import data as D
from core.paper import dividends, state as st


def last_raw_close(code):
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
    dividends.credit_dividends(state, today)  # 持仓除息入账（幂等）
    nav = state["cash"]
    for c, sh in state["holdings"].items():
        p = price_map.get(c)
        if p is None or pd.isna(p) or p <= 0:
            p = last_raw_close(c)  # 停牌股/缺价或0价沿用前价，而非计 0
        nav += sh * (p or 0)
    if state["nav"] and state["nav"][-1]["date"] == ds:
        state["nav"][-1]["nav"] = round(nav, 2)
    else:
        state["nav"].append({"date": ds, "nav": round(nav, 2)})
    st.save_state(pid, state)
    st.nav_path(pid).parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(state["nav"]).to_csv(st.nav_path(pid), index=False, encoding="utf-8-sig")
    return nav
