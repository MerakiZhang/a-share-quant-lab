"""模拟盘状态持久化：state.json / nav.csv 的读写与初始化。

路径解析走 `core.config.paths`（调用时读取），测试用
`paths.override(portfolios=tmp)` 隔离 IO，无需改模块常量。
"""
import json
from datetime import datetime

from core.config import paths
from core.schema import ROOT, PortfolioDef


def state_path(pid):
    return paths.current().portfolios / pid / "state.json"


def nav_path(pid):
    return paths.current().portfolios / pid / "nav.csv"


def load_state(pid):
    p = state_path(pid)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def save_state(pid, state):
    p = state_path(pid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def init_state(pdef: PortfolioDef):
    state = {"id": pdef.id, "pool": pdef.pool, "rule": pdef.rule,
             "created": datetime.now().isoformat(timespec="seconds"),
             "cash": pdef.capital, "holdings": {}, "last_rebalance": None,
             "trades": [], "nav": []}
    save_state(pdef.id, state)
    return state


def migrate_legacy():
    """旧 screener/paper_state.json 双规格 → 新 portfolios/。幂等。"""
    from core.paper import dividends

    old = ROOT / "screener" / "paper_state.json"
    if not old.exists():
        return
    legacy = json.loads(old.read_text(encoding="utf-8"))
    mapping = {"v2": "lm_v2_paper", "v3": "lm_v3_paper"}
    for spec, pid in mapping.items():
        if state_path(pid).exists():
            continue
        pf = legacy.get("portfolios", {}).get(spec)
        if pf is None:
            continue
        state = {"id": pid, "pool": "lm300500", "rule": f"lm_value_{spec}",
                 "created": legacy.get("created"), **pf}
        # 迁移状态补齐 holdings_since（旧字段缺失会导致分红永久漏记）
        if state.get("holdings"):
            since = state.setdefault("holdings_since", {})
            for c in state["holdings"]:
                since.setdefault(c, dividends.infer_since_date(state))
        save_state(pid, state)
        if pf.get("nav"):
            nav_path(pid).parent.mkdir(parents=True, exist_ok=True)
            import pandas as pd
            pd.DataFrame(pf["nav"]).to_csv(nav_path(pid), index=False, encoding="utf-8-sig")
        print(f"[迁移] {spec} -> {pid}")
