"""调仓窗口纪律：交易日历与窗口判定。

纪律（代码强制）：只在调仓月首个交易日执行；错过不补；当月已调仓不重复；
非交易日只更新净值不调仓。
"""
from datetime import date

import pandas as pd

from core import data as D

REBALANCE_MONTHS = {1, 4, 7, 10}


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
