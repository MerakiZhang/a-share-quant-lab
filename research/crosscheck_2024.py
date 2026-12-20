"""独立交叉验证：用纯 pandas 手工模拟 2024 年 WF 策略，对照 akquant 结果。

独立实现执行与记账（不复用 akquant），验证引擎结果无机制性偏差。
假设：执行日收盘价成交（hfq），滑点0.1%双边，佣金万2.5最低5元双边，
印花税卖出（2023-08-28起0.05%），过户费0.001%双边；停牌沿用前价。
"""
from pathlib import Path

import pandas as pd

import backtest_strategy as bs

DATA = Path(__file__).resolve().parent / "data"


def simulate(bars, schedule, start, end, cash=1_000_000):
    dates = sorted({d for df in bars.values() for d in df["date"]
                    if pd.Timestamp(start) <= d <= pd.Timestamp(end)})
    close = {c: df.set_index("date")["close"] for c, df in bars.items()}

    def px(c, d):
        s = close.get(c)
        if s is None:
            return None
        i = s.index.searchsorted(d, side="right") - 1
        if i < 0:
            return None
        return float(s.iloc[i])

    holdings = {}  # code -> shares
    cur_cash = cash
    equity = []
    for d in dates:
        ds = d.strftime("%Y-%m-%d")
        if ds in schedule:
            targets = schedule[ds]
            # 先卖（不在目标中的清仓，目标内的调到目标市值）
            port_value = cur_cash + sum(sh * (px(c, d) or 0) for c, sh in holdings.items())
            for c in list(holdings):
                p = px(c, d)
                if p is None:
                    continue
                target_sh = 0
                if c in targets:
                    target_val = port_value * targets[c]
                    target_sh = int(target_val / (p * 1.001) / 100) * 100
                delta = target_sh - holdings[c]
                if delta < 0:
                    proceeds = -delta * p * 0.999
                    comm = max(proceeds * 0.00025, 5)
                    stamp = proceeds * 0.0005
                    transfer = proceeds * 0.00001
                    cur_cash += proceeds - comm - stamp - transfer
                    holdings[c] += delta
                    if holdings[c] == 0:
                        del holdings[c]
            # 再买
            for c, w in targets.items():
                p = px(c, d)
                if p is None:
                    continue
                target_val = port_value * w
                have = holdings.get(c, 0)
                target_sh = int(target_val / (p * 1.001) / 100) * 100
                delta = target_sh - have
                if delta > 0:
                    cost = delta * p * 1.001
                    comm = max(cost * 0.00025, 5)
                    transfer = cost * 0.00001
                    if cost + comm + transfer <= cur_cash:
                        cur_cash -= cost + comm + transfer
                        holdings[c] = have + delta
        equity.append(cur_cash + sum(sh * (px(c, d) or 0) for c, sh in holdings.items()))
    s = pd.Series(equity, index=pd.DatetimeIndex(dates))
    return s


def main():
    bars = bs.load_bars()
    panel = pd.read_parquet(DATA / "panel.parquet")
    panel = panel[panel["code"].isin(bars)]
    calendar = bs.trading_calendar(bars)
    raw = bs.load_raw_close()
    weights, _ = bs.train_weights(panel, pd.Timestamp("2024-01-01"))
    sched = bs.build_schedule(panel, weights, calendar, raw,
                              start=pd.Timestamp("2023-12-01"), end=pd.Timestamp("2024-10-31"))
    sched = {d: w for d, w in sched.items() if d.startswith("2024")}
    eq = simulate(bars, sched, "2024-01-01", "2024-12-31")
    total = eq.iloc[-1] / eq.iloc[0] - 1
    dd = (eq / eq.cummax() - 1).min()
    print(f"[交叉验证2024] 手工模拟: 总收益 {total*100:+.2f}%  最大回撤 {dd*100:.2f}%")
    print(f"[交叉验证2024] akquant:  总收益 +28.62%  最大回撤 -12.40%")
    print(f"[交叉验证2024] 差异: {abs(total*100 - 28.62):.2f} 个百分点")


if __name__ == "__main__":
    main()