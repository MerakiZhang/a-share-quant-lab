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


def load_pool(pool_id) -> PoolDef:
    d = _load(CONFIG / "pools" / f"{pool_id}.yaml")
    return PoolDef(id=d["id"], universe=d.get("universe", {}), refresh=d.get("refresh", "quarterly"))


def load_rule(rule_id) -> RuleDef:
    d = _load(CONFIG / "rules" / f"{rule_id}.yaml")
    return RuleDef(**{k: v for k, v in d.items() if k in RuleDef.__dataclass_fields__})


def load_costs(name) -> CostProfile:
    p = CONFIG / "costs" / f"{name}.yaml"
    if not p.exists():
        return CostProfile(name=name)
    d = _load(p)
    return CostProfile(**{k: v for k, v in d.items() if k in CostProfile.__dataclass_fields__})


def load_portfolios() -> list:
    p = CONFIG / "portfolios.yaml"
    if not p.exists():
        return []
    return [PortfolioDef(**d) for d in _load(p)]


def list_pools():
    return sorted(p.stem for p in (CONFIG / "pools").glob("*.yaml"))


def list_rules():
    return sorted(p.stem for p in (CONFIG / "rules").glob("*.yaml"))