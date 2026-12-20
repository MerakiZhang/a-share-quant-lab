"""一键运行：取数 -> 双规格筛选 -> 报告 -> 模拟盘 -> 监测。

用法：~/.local/share/venvs/quant/bin/python run_v2.py
节奏：调仓月（1/4/7/10）首个交易日运行执行调仓；其余每周运行跟踪净值。
规格：v2=累计现金含量口径（原验证版）；v3=TTM+金融区分+小行业收缩（修正版）。
"""
import hashlib
import json
import sys
from datetime import date

import pandas as pd

import monitor
import paper
import screen_v2
from data_layer import get_spot
from v2_config import BASE_DIR, OUTPUT_DIR, TOP_N

sys.path.insert(0, str(BASE_DIR.parent / "research"))
from validate_v3 import composite as v3_composite, WEIGHTS as V3_WEIGHTS  # noqa: E402


def build_v3_targets(universe):
    d = universe.rename(columns={"pe": "pe_ttm"}).dropna(subset=list(V3_WEIGHTS))
    if len(d) < TOP_N:
        return {}
    d = d.assign(score=v3_composite(d, V3_WEIGHTS))
    d = d.dropna(subset=["score"]).sort_values("score", ascending=False).head(TOP_N)
    return {r["代码"]: 1.0 / TOP_N for _, r in d.iterrows()}


def config_hash():
    h = hashlib.md5()
    for f in ["v2_config.py", "screen_v2.py", "paper.py"]:
        h.update((BASE_DIR / f).read_bytes())
    return h.hexdigest()[:10]


def main():
    print("==== 1. 筛选与报告 ====")
    out = screen_v2.run()
    targets = {"v2": out["targets"], "v3": build_v3_targets(out["universe"])}
    print(f"[v3规格] Top{TOP_N} 候选 {len(targets['v3'])} 只")

    print("\n==== 2. 模拟盘（双规格） ====")
    state = paper.load_state() or paper.init_state()
    spot, _ = get_spot()
    price_map = dict(zip(spot["代码"].astype(str), pd.to_numeric(spot["最新价"], errors="coerce")))
    ok, msg = paper.rebalance_status(state, date.today())
    print(f"[模拟盘] 窗口状态: {msg}")
    if ok:
        paper.do_rebalance(state, targets, price_map, date.today())
    navs = paper.mark_to_market(state, price_map, date.today())
    for spec, nav in navs.items():
        print(f"[模拟盘:{spec}] 净值 {nav:,.0f}")

    print("\n==== 3. 监测与熔断 ====")
    status = monitor.run()
    status["config_hash"] = config_hash()
    (OUTPUT_DIR / "monitoring_status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n==== 完成 ====")
    print(f"候选池: {out['csv']}")
    print(f"报告:   {out['html']}")
    print(f"配置哈希: {config_hash()}")


if __name__ == "__main__":
    main()