"""红利税行情构建（仓库版）：hfq → hfq_tax，除息日起按 10% 税扣减。"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import paths  # noqa: E402
from core import data as D  # noqa: E402


def build_tax_bars(codes=None, force=False):
    div = pd.read_parquet(D.fundamental_path("dividends"))
    if codes is None:
        codes = [p.name for p in (paths.current().data / "market").iterdir() if p.is_dir()]
    n = 0
    for code in codes:
        out = D.market_path(code, "hfq_tax")
        hp, rp = D.market_path(code, "hfq"), D.market_path(code, "raw")
        if (out.exists() and not force) or not hp.exists():
            continue
        hfq = pd.read_parquet(hp).rename(columns=str.lower)
        if not rp.exists():
            hfq.to_parquet(out, index=False)
            continue
        raw = pd.read_parquet(rp).set_index("日期")["收盘"].sort_index()
        ev = div[div["代码"] == code]
        factor = pd.Series(1.0, index=hfq.index)
        events = []
        for _, e in ev.iterrows():
            ex = e["ex_date"]
            i = raw.index.searchsorted(ex, side="right") - 1
            if i < 0:
                continue
            close_ex, dps = float(raw.iloc[i]), float(e["dps"])
            if close_ex <= 0 or dps <= 0:
                continue
            j = hfq["date"].searchsorted(ex, side="left")
            events.append((j, (close_ex + 0.9 * dps) / (close_ex + dps)))
        for j, f in sorted(events):
            factor.iloc[j:] *= f
            n += 1
        for col in ["open", "high", "low", "close"]:
            hfq[col] = hfq[col] * factor
        out.parent.mkdir(parents=True, exist_ok=True)
        hfq.to_parquet(out, index=False)
    print(f"[税务行情] 完成，应用除息事件 {n} 个", flush=True)


if __name__ == "__main__":
    build_tax_bars()