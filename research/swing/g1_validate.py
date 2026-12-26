"""波段策略 G1：短周期反转信号验证（research/swing/PREREG.md 协议）。

不重叠采样（每h交易日一次），行业中性Rank IC + 头部组合毛收益 vs 往返成本。
数据：hfq_tax总收益行情 + raw价格/换手 + 面板eps_ttm(月端前向填充) + 双护栏。
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from core.factors import neutral_rank  # noqa: E402

OUT = ROOT / "research" / "swing" / "g1_results.json"
COST_RT = 0.0075  # 小盘单次往返成本（滑点0.3%×2+佣金+印花税+过户）


def main():
    panel = pd.read_parquet(D.panel_path("sc_liq"))
    codes = sorted(panel["code"].unique())
    ind = panel.sort_values("date").drop_duplicates("code", keep="last").set_index("code")["industry"]

    raw_px, raw_to, hfq_px, vol = {}, {}, {}, {}
    for c in codes:
        rp, hp = D.market_path(c, "raw"), D.market_path(c, "hfq_tax")
        if not (rp.exists() and hp.exists()):
            continue
        r = pd.read_parquet(rp).set_index("日期")
        h = pd.read_parquet(hp).set_index("date")
        raw_px[c] = r["收盘"]
        raw_to[c] = r["换手率"]
        hfq_px[c] = h["close"]
        vol[c] = h["volume"]
    raw_px = pd.DataFrame(raw_px).sort_index()
    raw_to = pd.DataFrame(raw_to).sort_index()
    hfq_px = pd.DataFrame(hfq_px).sort_index()
    vol = pd.DataFrame(vol).sort_index()
    cal = hfq_px.index
    print(f"[数据] {hfq_px.shape[1]} 只 × {len(cal)} 交易日", flush=True)

    # eps_ttm：面板月端 → 日频前向填充
    eps = panel.pivot_table(index="date", columns="code", values="eps_ttm", aggfunc="last")
    eps = eps.reindex(cal).ffill()

    amount = raw_px * vol                      # 日成交额（元）
    size = raw_px * vol / (raw_to / 100)       # 流通市值代理
    base_guard = (raw_px >= 3.0) & (eps >= 0.05) & (amount >= 3e7) & (size >= 2e9)

    ret = hfq_px.pct_change()
    vol20 = ret.rolling(20).std()
    signals = {
        "S1_rev5_h5": (hfq_px.pct_change(5), 5, True),
        "S2_rev10_h10": (hfq_px.pct_change(10), 10, True),
        "S3_rev20_lowvol_h10": (None, 10, False),  # 复合：-rank(rev20)-rank(vol20)
    }
    rev20 = hfq_px.pct_change(20)

    results = {}
    for name, (sig, h, lower_better) in signals.items():
        fwd = hfq_px.shift(-h) / hfq_px - 1
        valid_dates = cal[:len(cal) - h - 1]
        sample = valid_dates[::h]
        sample = sample[sample >= pd.Timestamp("2019-01-01")]
        ics, top_fwd = [], []
        for t in sample:
            g = base_guard.loc[t]
            if name.startswith("S3"):
                s = -(rev20.loc[t].rank(pct=True) + vol20.loc[t].rank(pct=True)) / 2
                lb = False
            else:
                s = sig.loc[t]
                lb = lower_better
            ok = g & s.notna() & fwd.loc[t].notna()
            if ok.sum() < 100:
                continue
            cs = pd.DataFrame({"x": s[ok], "fwd": fwd.loc[t][ok],
                               "industry": ind.reindex(s[ok].index).fillna("未知")})
            x = neutral_rank(cs, "x", "plain")
            ic = x.corr(cs["fwd"].rank())
            if pd.isna(ic):
                continue
            ics.append(-ic if lb else ic)  # 对齐：正=有效
            q = cs["x"].rank(pct=True)
            head = cs[q <= 0.2] if lb else cs[q >= 0.8]
            top_fwd.append(float(head["fwd"].mean()))
        s = pd.Series(ics)
        ir = float(s.mean() / s.std()) if s.std() > 0 else 0.0
        mean_top = float(np.mean(top_fwd))
        results[name] = {
            "holding_days": h, "n_samples": len(s),
            "aligned_ic": round(float(s.mean()), 4), "ir": round(ir, 3),
            "positive_rate": round(float((s > 0).mean()), 3),
            "top_quintile_gross_per_hold": round(mean_top, 5),
            "cost_roundtrip": COST_RT,
            "gross_covers_cost": mean_top > COST_RT,
            "gate_ic_ir": abs(float(s.mean())) >= 0.02 and ir >= 0.3,
        }
        r = results[name]
        print(f"[G1 {name}] IC {r['aligned_ic']:+.4f} IR {r['ir']:.2f} 正率 {r['positive_rate']*100:.0f}% "
              f"| 头部20%单次毛收益 {mean_top*100:+.2f}% vs 成本 {COST_RT*100:.2f}% "
              f"| IC/IR关 {'PASS' if r['gate_ic_ir'] else 'FAIL'} 成本关 {'PASS' if r['gross_covers_cost'] else 'FAIL'}", flush=True)
        OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()