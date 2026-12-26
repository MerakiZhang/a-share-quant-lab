"""配置 schema 与加载器：池子 / 规则 / 成本 / 组合 全部声明式。

扩展方式：加池子=config/pools/加yaml；加规则=config/rules/加yaml+PREREG；
加组合=config/portfolios.yaml加一行。core 代码零改动。
"""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"


@dataclass
class CostProfile:
    name: str = "standard"
    commission: float = 0.00025
    min_commission: float = 5.0
    stamp_tax_sell: float = 0.0005
    transfer_fee: float = 0.00001
    slippage: float = 0.001
    volume_limit_pct: float = 0.0
    lot_size: int = 100
    t_plus_one: bool = True


@dataclass
class PoolDef:
    id: str
    universe: dict = field(default_factory=dict)
    refresh: str = "quarterly"


@dataclass
class RuleDef:
    id: str
    status: str = "proposed"          # proposed/testing/validated/rejected/paper/retired
    factors: dict = field(default_factory=dict)      # 因子名 -> 权重
    lower_better: list = field(default_factory=list)
    financials: str = "none"          # none/renorm/exclude（银行|证券|保险）
    neutralize: dict = field(default_factory=lambda: {"industry": "plain", "size": False})
    rebalance: str = "quarterly"
    top_n: int = 25
    filters: dict = field(default_factory=dict)
    costs: str = "standard"
    benchmark: list = field(default_factory=lambda: ["pool_ew"])
    gates: dict = field(default_factory=dict)
    prereg: str = ""
    pool_compat: list = field(default_factory=list)  # 空=不限池子
    capacity_note: str = ""


@dataclass
class PortfolioDef:
    id: str
    pool: str
    rule: str
    capital: float = 1_000_000
    start: str = ""
    base_rule: str = ""    # 兼容旧实现的因子完整性基础规则（可选）
    top_n: int = 0         # 组合级持仓数覆盖（0=用规则top_n）；规则研究规格不变，执行层切头部
    rebalance: str = ""    # 组合级调仓频率覆盖（""=用规则；monthly/quarterly）


def _load(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


# 嵌套配置的合法键（防止 YAML 拼写错误静默失效）
ALLOWED_FILTER_KEYS = {"exclude_st", "min_amount", "min_market_cap", "pe_range", "pb_max",
                       "min_price", "min_eps_ttm", "require_cols"}
ALLOWED_NEUTRALIZE_KEYS = {"industry", "size_quintile"}
ALLOWED_UNIVERSE_KEYS = {"base", "indices", "exclude", "filters"}
ALLOWED_POOL_FILTER_KEYS = {"min_amount", "min_cap"}


def _validated(d, cls, path, nested=None):
    unknown = sorted(set(d) - set(cls.__dataclass_fields__))
    if unknown:
        raise ValueError(f"[配置校验] {path} 含未知键 {unknown}（拼写错误或字段已废弃；"
                         f"合法键: {sorted(cls.__dataclass_fields__)}）")
    for k, allowed in (nested or {}).items():
        if k in d and isinstance(d[k], dict):
            bad = sorted(set(d[k]) - set(allowed))
            if bad:
                raise ValueError(f"[配置校验] {path} 的 {k} 含未知键 {bad}（合法键: {sorted(allowed)}）")
    return d


def load_pool(pool_id) -> PoolDef:
    p = CONFIG / "pools" / f"{pool_id}.yaml"
    d = _load(p)
    _validated(d, PoolDef, p)
    u = d.get("universe") or {}
    if isinstance(u, dict):
        bad = sorted(set(u) - ALLOWED_UNIVERSE_KEYS)
        if bad:
            raise ValueError(f"[配置校验] {p} 的 universe 含未知键 {bad}")
        if isinstance(u.get("filters"), dict):
            bad2 = sorted(set(u["filters"]) - ALLOWED_POOL_FILTER_KEYS)
            if bad2:
                raise ValueError(f"[配置校验] {p} 的 universe.filters 含未知键 {bad2}")
    return PoolDef(id=d["id"], universe=d.get("universe", {}), refresh=d.get("refresh", "quarterly"))


def load_rule(rule_id) -> RuleDef:
    p = CONFIG / "rules" / f"{rule_id}.yaml"
    d = _load(p)
    _validated(d, RuleDef, p, nested={"filters": ALLOWED_FILTER_KEYS, "neutralize": ALLOWED_NEUTRALIZE_KEYS})
    return RuleDef(**{k: v for k, v in d.items() if k in RuleDef.__dataclass_fields__})


def load_costs(name) -> CostProfile:
    p = CONFIG / "costs" / f"{name}.yaml"
    if not p.exists():
        return CostProfile(name=name)
    d = _load(p)
    _validated(d, CostProfile, p)
    return CostProfile(**{k: v for k, v in d.items() if k in CostProfile.__dataclass_fields__})


def load_portfolios() -> list:
    p = CONFIG / "portfolios.yaml"
    if not p.exists():
        return []
    items = _load(p) or []
    out = []
    for d in items:
        _validated(d, PortfolioDef, p)
        pf = PortfolioDef(**d)
        rp = CONFIG / "rules" / f"{pf.rule}.yaml"
        if not rp.exists():
            raise ValueError(f"[配置校验] 组合 {pf.id} 引用的规则文件不存在: {rp}")
        st = (_load(rp) or {}).get("status", "proposed")
        if st in ("retired", "rejected"):
            raise ValueError(f"[配置校验] 组合 {pf.id} 引用了状态为 {st} 的规则 {pf.rule}，不得用于活跃组合")
        out.append(pf)
    return out


def list_pools():
    return sorted(p.stem for p in (CONFIG / "pools").glob("*.yaml"))


def list_rules():
    return sorted(p.stem for p in (CONFIG / "rules").glob("*.yaml"))