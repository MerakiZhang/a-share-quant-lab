"""调仓频率对照：top5 规格（lm Top2 / sc Top3）月度 vs 季度。

回答"收益差是不是调仓太慢"：同权重同成本同WF协议，只改调仓月份。
月度换手约4倍，成本自动计入。输出 research/top5_freq_results.json。
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
for p in [ROOT, ROOT / "research", ROOT / "research" / "sc_liq"]:
    sys.path.insert(0, str(p))

from core import data as D  # noqa: E402
from core import pipeline as PL  # noqa: E402
from core.schema import load_costs  # noqa: E402
import backtest_strategy as bs  # noqa: E402
import backtest_v3 as v3  # noqa: E402
import sc_backtest as scb  # noqa: E402

OUT = ROOT / "research" / "top5_freq_results.json"
results = {}
YEARS = [2023, 2024, 2025, 2026]


def periods(monthly=False):
    # 月度：信号窗需包含 11 月末（12 月首个交易日执行）；季度：信号到 10-31 即可
    sig_full_end = pd.Timestamp("2026-11-30") if monthly else pd.Timestamp("2026-10-31")
    ps = [("full", "2019-07-01", "2026-12-18", pd.Timestamp("2019-01-01"), sig_full_end)]
    for y in YEARS:
        end = f"{y}-12-18" if y == 2026 else f"{y}-12-31"
        sig_end = pd.Timestamp(f"{y}-11-30") if monthly else pd.Timestamp(f"{y}-10-31")
        ps.append((f"wf_{y}", f"{y}-01-01", end, pd.Timestamp(f"{y-1}-12-01"), sig_end))
    return ps


def run_lm(monthly):
    panel = pd.read_parquet(D.panel_path("lm300500"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw = PL.load_raw_close(codes)
    cal = bs.trading_calendar(bars)
    tag = "monthly" if monthly else "quarterly"
    old = bs.QUARTER_MONTHS
    bs.QUARTER_MONTHS = set(range(1, 13)) if monthly else {3, 6, 9, 12}
    try:
        for name, start, end, sig_start, sig_end in periods(monthly):
            if name == "full":
                weights = v3.REVISED_TTM
            else:
                y = int(name.split("_")[1])
                weights, _ = v3.train_weights_v3(panel, pd.Timestamp(f"{y}-01-01"))
                if not weights:
                    weights = v3.REVISED_TTM
            s = v3.build_schedule_v3(panel, weights, cal, raw, fin_mode="renorm",
                                     start=sig_start, end=sig_end, top_n=2)
            s = {d: w for d, w in s.items() if start <= d <= end}
            r = bs.run_bt(bars, s, start, end)
            p = bs.perf(r, start, end)
            results[f"lm_{name}_{tag}"] = p
            print(f"[lm {tag} {name}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}%", flush=True)
            OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    finally:
        bs.QUARTER_MONTHS = old


def run_sc(monthly):
    panel = pd.read_parquet(D.panel_path("sc_liq"))
    codes = sorted(panel["code"].unique())
    bars = D.load_bars(codes, "hfq_tax")
    raw = PL.load_raw_close(codes)
    cal = D.trading_calendar(bars)
    cost = load_costs("smallcap")
    cost.slippage = 0.003
    tag = "monthly" if monthly else "quarterly"
    old = scb.QUARTERS
    HYP_W = {k: 1.0 / len(scb.HYP) for k in scb.HYP}  # 兜底真权重（原写法把方向字典当权重）
    try:
        for name, start, end, sig_start, sig_end in periods(monthly):
            # 训练固定用季度口径（不随回测频率改变，否则月度训练样本被 12 倍重叠污染）
            scb.QUARTERS = old
            if name == "full":
                weights, _ = scb.train_weights(panel, pd.Timestamp("2023-01-01"))
            else:
                y = int(name.split("_")[1])
                weights, _ = scb.train_weights(panel, pd.Timestamp(f"{y}-01-01"))
            if not weights:
                weights = HYP_W
            scb.QUARTERS = list(range(1, 13)) if monthly else [3, 6, 9, 12]
            # 与生产 sc 规则口径一致：双护栏开启（price>=3、eps_ttm>=0.05）
            s = scb.build_schedule(panel, weights, cal, raw, sig_start, sig_end, top_n=3, guard=True)
            s = {d: w for d, w in s.items() if start <= d <= end}
            r = PL.run_backtest(bars, s, cost, start, end, cash=1_000_000)
            p = PL.perf(r, start, end)
            results[f"sc_{name}_{tag}"] = p
            print(f"[sc {tag} {name}] 年化{p['annual_return']*100:+.1f}% 回撤{p['max_drawdown']*100:.1f}%", flush=True)
            OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    finally:
        scb.QUARTERS = old


if __name__ == "__main__":
    run_lm(monthly=False)
    run_lm(monthly=True)
    run_sc(monthly=False)
    run_sc(monthly=True)
    for asset in ["lm", "sc"]:
        q = [results[f"{asset}_wf_{y}_quarterly"]["annual_return"] for y in YEARS]
        m = [results[f"{asset}_wf_{y}_monthly"]["annual_return"] for y in YEARS]
        print(f"[汇总 {asset}] 季度WF均值 {sum(q)/4*100:+.1f}% vs 月度 {sum(m)/4*100:+.1f}%", flush=True)