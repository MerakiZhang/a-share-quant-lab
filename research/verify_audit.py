"""审核结论的实证核查：
1. 成交价到底是当日收盘还是次日开盘？（前视论断是否成立）
2. 现金含量因子是否有季节性？近期衰减能否用季节性解释？
3. 不重叠采样下显著性是否缩水？（t值夸大论断）
"""
import numpy as np
import pandas as pd

import backtest_strategy as bs

DATA = bs.DATA


def check_fill_price():
    bars = bs.load_bars()
    panel = pd.read_parquet(DATA / "panel.parquet")
    panel = panel[panel["code"].isin(bars)]
    calendar = bs.trading_calendar(bars)
    raw = bs.load_raw_close()
    weights, _ = bs.train_weights(panel, pd.Timestamp("2024-01-01"))
    sched = bs.build_schedule(panel, weights, calendar, raw,
                              start=pd.Timestamp("2023-12-01"), end=pd.Timestamp("2024-10-31"))
    sched = {d: w for d, w in sched.items() if d.startswith("2024")}
    res = bs.run_bt(bars, sched, "2024-01-01", "2024-12-31")
    od = res.orders_df
    od = od[od["status"] == "filled"].copy()
    hfq = {c: df.set_index("date") for c, df in bars.items()}
    rows = []
    for _, o in od.head(400).iterrows():
        c = o["symbol"]
        d = pd.Timestamp(str(o["created_at_iso"])[:10])
        if c not in hfq:
            continue
        s = hfq[c]
        i = s.index.searchsorted(d, side="right") - 1
        if i < 0 or i + 1 >= len(s):
            continue
        close_today = float(s.iloc[i]["close"])
        open_next = float(s.iloc[i + 1]["open"])
        ap = float(o["avg_price"])
        rows.append({
            "vs_today_close": abs(ap / close_today - 1),
            "vs_next_open": abs(ap / open_next - 1),
        })
    df = pd.DataFrame(rows)
    print(f"[核查1] 成交价偏差中位数: 距当日收盘 {df['vs_today_close'].median()*100:.3f}% | 距次日开盘 {df['vs_next_open'].median()*100:.3f}%")
    print(f"[核查1] 样本 {len(df)} 笔；距当日收盘<0.15%占比 {(df['vs_today_close']<0.0015).mean()*100:.0f}%")


def check_seasonality():
    panel = pd.read_parquet(DATA / "panel.parquet")
    panel["rq_month"] = panel["report_q"].str[4:6].astype(int)
    g = panel.groupby("rq_month")["cash_quality"]
    print("[核查2] 现金含量按财报期: 均值 / 负值占比")
    for m, sub in g:
        print(f"  {m}月报: mean={sub.mean():.2f} 负值占比={(sub < 0).mean()*100:.0f}%")
    # 现金含量 3月行业中性 IC 按财报期月份分组（全期 vs 近24月）
    cutoff = panel["date"].max() - pd.DateOffset(months=24)
    for label, p in [("全期", panel), ("近24月", panel[panel["date"] >= cutoff])]:
        ics = {}
        for t, cs in p.groupby("date"):
            d = cs[["cash_quality", "fwd_ret_3m", "industry", "rq_month"]].dropna(subset=["cash_quality", "fwd_ret_3m"])
            if len(d) < 30:
                continue
            x = d["cash_quality"].rank(pct=True)
            ind = d["industry"].fillna("未知")
            x = x - x.groupby(ind).transform("mean")
            ic = x.corr(d["fwd_ret_3m"].rank())
            if not pd.isna(ic):
                ics.setdefault(int(d["rq_month"].iloc[0]), []).append(ic)
        print(f"[核查2] {label} 现金含量IC按财报期: " +
              ", ".join(f"{m}月报={np.mean(v):+.4f}(n={len(v)})" for m, v in sorted(ics.items())))


def check_nonoverlap():
    panel = pd.read_parquet(DATA / "panel.parquet")
    scores = pd.Series(0.0, index=panel.index)
    ok = pd.Series(True, index=panel.index)
    for f, (w, lb) in bs.REVISED.items():
        r = pd.Series(np.nan, index=panel.index)
        for t, cs in panel.groupby("date"):
            x = cs[f].rank(pct=True)
            ind = cs["industry"].fillna("未知")
            x = x - x.groupby(ind).transform("mean")
            r.loc[cs.index] = -x if lb else x
        scores += w * r.fillna(0)
        ok &= r.notna()
    panel["score"] = scores.where(ok)
    q_ends = panel[panel["date"].dt.month.isin([3, 6, 9, 12])]
    ics = []
    for t, cs in q_ends.groupby("date"):
        d = cs[["score", "fwd_ret_3m"]].dropna()
        if len(d) < 30:
            continue
        ics.append(d["score"].rank().corr(d["fwd_ret_3m"].rank()))
    s = pd.Series(ics)
    t = s.mean() / s.std() * np.sqrt(len(s))
    print(f"[核查3] 不重叠(季末采样,3月持有): IC={s.mean():+.4f} IR={s.mean()/s.std():+.2f} n={len(s)} t={t:.2f}")
    print(f"[核查3] 对照月度重叠口径: IC=+0.0481 IR=+0.54 n=92 t=5.0")


if __name__ == "__main__":
    check_fill_price()
    check_seasonality()
    check_nonoverlap()