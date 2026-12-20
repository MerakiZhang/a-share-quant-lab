"""阶段3数据准备：补全 hfq 完整 OHLCV（回测撮合需要开高低量）+ 沪深300指数日线。

缓存到 data/hist_hfq_full/{code}.parquet，断点续传。
"""
import time
from pathlib import Path

import akshare as ak
import pandas as pd

from build_history import (
    DATA, HIST_END, HIST_START, THROTTLE, _tx_symbol, fetch_retry, get_constituents,
)


def main():
    cons = get_constituents()
    codes = cons["code"].tolist()
    out = DATA / "hist_hfq_full"
    out.mkdir(parents=True, exist_ok=True)
    failed = []
    for i, c in enumerate(codes):
        p = out / f"{c}.parquet"
        if p.exists():
            continue
        try:
            df = fetch_retry(
                ak.stock_zh_a_hist_tx, symbol=_tx_symbol(c),
                start_date=HIST_START, end_date=HIST_END, adjust="hfq",
            )
            df["date"] = pd.to_datetime(df["date"])
            df.to_parquet(p, index=False)
        except Exception as e:
            failed.append(c)
            print(f"[失败] {c}: {type(e).__name__} {e}", flush=True)
        time.sleep(THROTTLE)
        if (i + 1) % 50 == 0:
            print(f"[OHLCV进度] {i+1}/{len(codes)}，失败 {len(failed)}", flush=True)
    print(f"[OHLCV] 完成，失败 {len(failed)}: {failed}", flush=True)

    # 沪深300指数（新浪源，避开东财限流）
    ip = DATA / "index_000300.parquet"
    if not ip.exists():
        idx = fetch_retry(ak.stock_zh_index_daily, symbol="sh000300")
        idx.to_parquet(ip, index=False)
        print(f"[指数] 沪深300: {len(idx)} 行，列 {list(idx.columns)}", flush=True)


if __name__ == "__main__":
    main()