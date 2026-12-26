"""sc_liq 全量 walk-forward + 压力回测（严格按 PREREG）。

预注册参数（运行前锁定）：
  - Top 30 等权，季度调仓
  - WF选权：不重叠季末3月IC，|IC|>=0.02 且对齐IR>=0.3 且正率>55%，权重∝对齐IR
  - 打分中性化：行业plain + 市值五分位序贯去均值（size因子自身仅行业中性）
  - 成本：smallcap（滑点0.3%、参与率<=10%）；敏感性0.5%
  - 门槛：G2 样本外超额(vs池等权,同成本)均值>3pp/年；G3 2024股灾段可解释+成交率真实
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research" / "sc_liq"))

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.schema import load_costs  # noqa: E402
from research.sc_liq.ew_benchmark import analytical_ew, perf_nav  # noqa: E402

TOP_N = 30
HYP = {"turnover_20d": True, "reversal_20d": True, "vol_60d": True,
       "cash_quality_ttm": False, "pb": True, "size": True}
QUARTERS = [3, 6, 9, 12]


def neutral_sc(cs, col):
    x = cs[col].rank(pct=True)
    ind = cs["industry"].fillna("未知")
    x = x - x.groupby(ind).transform("mean")
    if col != "size" and cs["size"].notna().sum() >= 30:
        sq = pd.qcut(cs["size"].rank(method="first"), 5, labels=False)
        x = x - x.groupby(sq).transform("mean")
    return x


def score_cs(cs, weights):
    s = pd.Series(0.0, index=cs.index)
    for f, w in weights.items():
        x = neutral_sc(cs, f)
        s += w * (-x if HYP[f] else x)
    return s


def factor_ic_train(train, f):
    ics = []
    for t, cs in train.groupby("date"):
        cols = list(dict.fromkeys([f, "fwd_ret_3m", "industry", "size"]))
        d = cs[cols].dropna(subset=[f, "fwd_ret_3m"])
        if len(d) < 30:
            continue
        ic = neutral_sc(d, f).corr(d["fwd_ret_3m"].rank())
        if not pd.isna(ic):
            ics.append(ic)
    if len(ics) < 6:
        return None
    s = pd.Series(ics)
    aligned = s * (-1 if HYP[f] else 1)
    std = s.std()
    return {"ic": float(s.mean()), "ir": float(aligned.mean() / std) if std > 0 else 0.0,
            "pos": float((aligned > 0).mean()), "n": len(s)}


def train_weights(panel, train_end):
    train = panel[(panel["date"] < train_end) & panel["date"].dt.month.isin(QUARTERS)]
    stats = {f: factor_ic_train(train, f) for f in HYP}
    stats = {f: s for f, s in stats.items() if s}
    picked = {f: s for f, s in stats.items()
              if abs(s["ic"]) >= 0.02 and s["ir"] >= 0.3 and s["pos"] > 0.55}
    if len(picked) < 2:  # G1门槛在训练窗内同样执行
        return None, stats
    tot = sum(s["ir"] for s in picked.values())
    return {f: s["ir"] / tot for f, s in picked.items()}, stats


def build_schedule(panel, weights, calendar, raw_close, start=None, end=None, equal_weight=False, top_n=None, guard=False):
    n = top_n or TOP_N
    schedule = {}
    for t, cs in panel.groupby("date"):
        if t.month not in QUARTERS:
            continue
        if (start is not None and t < start) or (end is not None and t > end):
            continue
        after = calendar[calendar > t]
        if len(after) == 0:
            continue
        exec_date = after[0]
        if equal_weight:
            targets = {c: 1.0 / len(cs) for c in cs["code"]}
        else:
            if guard:  # 双护栏（2026-12-26预注册）：价格>=3元缓冲面值线 + EPS_TTM>=0.05挡比值假象
                cs = cs[(cs["price"] >= 3.0) & (cs["eps_ttm"] >= 0.05)]
            d = cs.dropna(subset=list(weights))
            if len(d) < n:
                continue
            d = d.assign(score=score_cs(d, weights)).dropna(subset=["score"])
            d = d.sort_values("score", ascending=False)
            targets = {}
            for row in d.itertuples(index=False):
                if len(targets) >= n:
                    break
                if PL.limit_up_closed(row.code, exec_date, raw_close):
                    continue
                targets[row.code] = 1.0 / n
        schedule[exec_date.strftime("%Y-%m-%d")] = targets
    return schedule


def main():
    panel = pd.read_parquet(D.panel_path("sc_liq"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw_close = PL.load_raw_close(codes)
    calendar = D.trading_calendar(bars)
    cost = load_costs("smallcap")
    print(f"[数据] 面板{len(panel)}行 / 税务行情{len(bars)}只 / 滑点{cost.slippage*100:.1f}% 参与率{cost.volume_limit_pct*100:.0f}%", flush=True)

    results, curves = {}, {}
    periods = [("full", "2019-07-01", "2026-12-18", pd.Timestamp("2019-01-01"), pd.Timestamp("2026-10-31"))]
    for y in [2023, 2024, 2025, 2026]:
        end = f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        periods.append((f"wf_{y}", f"{y}-01-01", end, pd.Timestamp(f"{y-1}-12-01"), pd.Timestamp(f"{y}-10-31")))

    for slip in [0.003, 0.005]:
        cost.slippage = slip
        tag = f"s{int(slip*1000)}"
        for name, start, end, sig_start, sig_end in periods:
            if name.startswith("wf_"):
                year = int(name.split("_")[1])
                weights, stats = train_weights(panel, pd.Timestamp(f"{year}-01-01"))
                wdesc = {f: round(w, 3) for f, w in weights.items()} if weights else "不足2因子->等权"
                print(f"[{tag} {name}] 选权: {wdesc}", flush=True)
                if weights:
                    sched = build_schedule(panel, weights, calendar, raw_close, sig_start, sig_end)
                else:
                    sched = build_schedule(panel, HYP, calendar, raw_close, sig_start, sig_end, equal_weight=True)
            else:
                weights, _ = train_weights(panel, pd.Timestamp("2023-01-01"))  # 全区间参考：2019-2022训练窗（样本内，明示）
                if weights is None:
                    raise RuntimeError("全区间训练窗无达标因子，终止")
                wdesc_full = {f: round(w, 3) for f, w in weights.items()}
                print(f"[{tag} full] 训练窗(2019-2022)选权: {wdesc_full}", flush=True)
                sched = build_schedule(panel, weights, calendar, raw_close, sig_start, sig_end)
            sched = {d: w for d, w in sched.items() if start <= d <= end}
            res = PL.run_backtest(bars, sched, cost, start, end, cash=1_000_000)
            p = PL.perf(res, start, end)
            key = f"{name}_{tag}"
            results[key] = p
            if name.startswith("wf_") or name == "full":
                results[key]["weights"] = wdesc if name.startswith("wf_") else "见日志"
            eq = res.equity_curve_daily
            if isinstance(eq, pd.Series):
                eq.to_csv(ROOT / "research" / "sc_liq" / f"equity_{key}.csv", encoding="utf-8-sig")
            od = res.orders_df
            if od is not None and len(od):
                results[key]["fill_rate"] = float((od["status"] == "filled").mean())
            print(f"[{tag} {name}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}% 成交率{results[key].get('fill_rate', 1)*100:.0f}%", flush=True)
            # 等权基准：解析法（精确等权算术+精确换手成本；lm标定引擎法偏高~2.5-3pp，G2另报保守界）
            ew_nav = analytical_ew(bars, list(sched.keys()), cost, start, end)
            results[f"ew_{name}_{tag}"] = perf_nav(ew_nav)
            print(f"[{tag} {name}] 等权(解析)年化{results[f'ew_{name}_{tag}']['annual_return']*100:+.1f}%", flush=True)
            (ROOT / "research" / "sc_liq" / "backtest_results.json").write_text(
                json.dumps({"results": results}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 中证2000基准
    idx = pd.read_parquet(D.index_path("932000"))
    idx["日期"] = pd.to_datetime(idx["日期"])
    idx = idx.set_index("日期").sort_index()
    for name, start, end, _, _ in periods:
        s = idx["收盘"][(idx.index >= start) & (idx.index <= end)]
        total = s.iloc[-1] / s.iloc[0] - 1
        years = len(s) / 252
        results[f"csi2000_{name}"] = {"total_return": float(total), "annual_return": float((1 + total) ** (1 / years) - 1)}

    # G2/G3 裁决（等权基准键含滑点标签；保守界扣除lm标定的2.5pp方法差）
    exc = []
    for y in [2023, 2024, 2025, 2026]:
        k = f"wf_{y}_s3"
        exc.append((results[k]["annual_return"] - results[f"ew_wf_{y}_s3"]["annual_return"]) * 100)
    g2 = float(np.mean(exc)) > 3
    g2_conservative = float(np.mean(exc)) - 2.5 > 3
    eq24 = pd.read_csv(ROOT / "research" / "sc_liq" / "equity_wf_2024_s3.csv", index_col=0, parse_dates=True).iloc[:, 0]
    eq24.index = eq24.index.tz_localize(None)
    seg = eq24[(eq24.index >= "2024-01-01") & (eq24.index <= "2024-02-29")]
    crash_ret = float(seg.iloc[-1] / seg.iloc[0] - 1) if len(seg) > 1 else None
    crash_dd = float((seg / seg.cummax() - 1).min()) if len(seg) > 1 else None
    verdict = {"G2_excess_by_year_pp": [round(x, 2) for x in exc], "G2_mean_pp": round(float(np.mean(exc)), 2),
               "G2_pass": g2, "G2_conservative_pass": g2_conservative,
               "benchmark_note": "解析法等权；lm标定引擎法偏高~2.5pp，保守界已扣除",
               "crash_2024_jan_feb_return": crash_ret, "crash_2024_jan_feb_maxdd": crash_dd,
               "fill_rate_2024": results.get("wf_2024_s3", {}).get("fill_rate")}
    out = {"results": results, "verdict": verdict}
    (ROOT / "research" / "sc_liq" / "backtest_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\n[裁决]", json.dumps(verdict, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()