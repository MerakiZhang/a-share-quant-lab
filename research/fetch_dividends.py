"""批次A2：拉取全市场分红方案（按财报期），供红利税建模。

除权除息日 + 每股现金分红（现金分红比例/10）-> data/dividends.parquet
"""
import time

import akshare as ak
import pandas as pd

from build_history import DATA, fetch_retry, quarter_ends


def main():
    frames = []
    qs = quarter_ends()
    for i, q in enumerate(qs):
        p = DATA / f"fhps_{q}.parquet"
        if p.exists():
            df = pd.read_parquet(p)
        else:
            df = fetch_retry(ak.stock_fhps_em, date=q)
            df.to_parquet(p, index=False)
            time.sleep(1.0)
        frames.append(df)
        print(f"[分红 {i+1}/{len(qs)}] {q}: {len(df)} 条", flush=True)
    all_df = pd.concat(frames, ignore_index=True)
    all_df["代码"] = all_df["代码"].astype(str)
    div = all_df[["代码", "名称", "现金分红-现金分红比例", "除权除息日", "方案进度", "股权登记日"]].copy()
    div = div.rename(columns={"现金分红-现金分红比例": "dps10", "除权除息日": "ex_date"})
    div["dps"] = pd.to_numeric(div["dps10"], errors="coerce") / 10.0
    div["ex_date"] = pd.to_datetime(div["ex_date"], errors="coerce")
    div = div.dropna(subset=["ex_date", "dps"])
    div = div[div["dps"] > 0]
    div = div.drop_duplicates(subset=["代码", "ex_date"], keep="last")
    div.to_parquet(DATA / "dividends.parquet", index=False)
    print(f"[分红] 有效除息事件 {len(div)} 条（{div['代码'].nunique()} 只），"
          f"{div['ex_date'].min().date()} ~ {div['ex_date'].max().date()}", flush=True)


if __name__ == "__main__":
    main()