"""批次A2：构建红利税后复权行情（hist_hfq_tax）。

hfq 含全额分红再投资；季度持有（1月-1年）分红缴 10%。
除息日起对 hfq 序列乘以 (close_ex + 0.9*dps)/(close_ex + dps)。
近似说明：统一按 10%（持有>1年免税会被高估税，偏保守）；<1月20%情形极少。
"""
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent / "data"


def main():
    div = pd.read_parquet(DATA / "dividends.parquet")
    out = DATA / "hist_hfq_tax"
    out.mkdir(parents=True, exist_ok=True)
    n_events = 0
    for p in sorted((DATA / "hist_hfq_full").glob("*.parquet")):
        code = p.stem
        hfq = pd.read_parquet(p)
        raw_p = DATA / "hist_raw" / f"{code}.parquet"
        if not raw_p.exists():
            hfq.to_parquet(out / p.name, index=False)
            continue
        raw = pd.read_parquet(raw_p).set_index("日期")["收盘"].sort_index()
        ev = div[div["代码"] == code]
        factor = pd.Series(1.0, index=hfq.index)
        cum = 1.0
        events = []
        for _, e in ev.iterrows():
            ex = e["ex_date"]
            i = raw.index.searchsorted(ex, side="right") - 1
            if i < 0:
                continue
            close_ex = float(raw.iloc[i])
            dps = float(e["dps"])
            if close_ex <= 0 or dps <= 0:
                continue
            f = (close_ex + 0.9 * dps) / (close_ex + dps)
            j = hfq["date"].searchsorted(ex, side="left")
            events.append((j, f))
            n_events += 1
        for j, f in sorted(events):
            cum *= f
            factor.iloc[j:] *= f
        for col in ["open", "high", "low", "close"]:
            hfq[col] = hfq[col] * factor
        hfq.to_parquet(out / p.name, index=False)
    print(f"[税务行情] 完成，应用除息事件 {n_events} 个")


if __name__ == "__main__":
    main()