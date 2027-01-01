"""lm 重研：在仓库 lm 面板上追加价量/动量因子，并标注生产筛选通过标记。

因子（均为月末时点 t 可得，数据 ≤ t，10 天容差与面板一致）：
  reversal_20d = close_t / close_{t-20} - 1
  vol_60d      = 过去60日收益率标准差
  turnover_20d = 20日均换手率
  momentum_12_1= close_{t-21} / close_{t-252} - 1（12个月剔除最近1个月）
输出：research/lm_rebuild/panel.parquet（含 pass_base 列）
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.domain.filters import apply_filters  # noqa: E402
from core.schema import load_rule  # noqa: E402

OUT = Path(__file__).resolve().parent / "panel.parquet"


def main():
    base = pd.read_parquet(D.panel_path("lm300500"))
    codes = sorted(base["code"].unique())
    rev, vol, to, mom = {}, {}, {}, {}
    for c in codes:
        hp, rp = D.market_path(c, "hfq"), D.market_path(c, "raw")
        if not (hp.exists() and rp.exists()):
            continue
        h = pd.read_parquet(hp).rename(columns=str.lower)
        r = pd.read_parquet(rp)
        h["date"] = pd.to_datetime(h["date"])
        r["日期"] = pd.to_datetime(r["日期"])
        hs = h.set_index("date").sort_index()
        rs = r.set_index("日期").sort_index()
        close = hs["close"]
        ret = close.pct_change()
        rev[c] = close / close.shift(20) - 1
        vol[c] = ret.rolling(60).std()
        to[c] = rs["换手率"].rolling(20).mean()
        mom[c] = close.shift(21) / close.shift(252) - 1

    def sample(series_map, c, t):
        s = series_map.get(c)
        if s is None:
            return np.nan
        i = s.index.searchsorted(t, side="right") - 1
        if i < 0 or (t - s.index[i]).days > 10:
            return np.nan
        v = s.iloc[i]
        return float(v) if pd.notna(v) else np.nan

    base["reversal_20d"] = [sample(rev, r.code, r.date) for r in base.itertuples()]
    base["vol_60d"] = [sample(vol, r.code, r.date) for r in base.itertuples()]
    base["turnover_20d"] = [sample(to, r.code, r.date) for r in base.itertuples()]
    base["momentum_12_1"] = [sample(mom, r.code, r.date) for r in base.itertuples()]

    # 生产基础筛选标记（沿用 lm_value_v3 的排雷条件；require_cols 由各规则自行决定）
    rule = load_rule("lm_value_v3")
    f = dict(rule.filters)
    f.pop("require_cols", None)
    base["amount"] = base["size"] * base["turnover"] / 100.0
    base["market_cap"] = base["size"]
    keep_idx = apply_filters(base, f, []).index
    base["pass_base"] = base.index.isin(keep_idx)
    print(f"[面板] {len(base)} 行，pass_base {int(base['pass_base'].sum())} 行 | "
          f"新因子非空: " + ", ".join(f"{k}={int(base[k].notna().sum())}" for k in
                                     ["reversal_20d", "vol_60d", "turnover_20d", "momentum_12_1"]), flush=True)
    base.to_parquet(OUT, index=False)
    print(f"[面板] 已写 {OUT}", flush=True)


if __name__ == "__main__":
    main()
