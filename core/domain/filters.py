"""规则筛选条件：生产 screen 与研究验证/回测共用，防止「研究口径 ≠ 生产口径」。

纯函数，无 IO（不读盘、不写盘），只对传入的 DataFrame 做过滤。

统一要求输入列（调用方负责构造）：
  name, price, amount, market_cap, pe_ttm, pb, eps_ttm（以及 require_cols 里的因子列）

面板侧用 normalize_panel_columns 补齐 amount / market_cap：
  amount     = size × turnover / 100（size 为流通市值代理，turnover 为百分数）
  market_cap = size（流通市值代理；与生产「总市值」存在细微口径差，
               lm 成分为大中盘几乎不触边界）

Phase 2 收敛前，这段补列逻辑在 core/filters、core/monitor、pipelines/reweight
三处各复制一份；现统一为 normalize_panel_columns。
"""


def apply_filters(df, rule_filters, factor_names=()):
    """按规则筛选条件过滤截面。返回过滤后的 DataFrame（不修改入参）。"""
    f = rule_filters or {}
    d = df
    if "price" in d:
        d = d[d["price"].notna()]
    if f.get("exclude_st", True) and "name" in d:
        d = d[~d["name"].astype(str).str.contains("ST|退", na=False)]
    if "min_amount" in f:
        d = d[d["amount"].notna() & (d["amount"] >= f["min_amount"])]
    if "min_market_cap" in f:
        d = d[d["market_cap"].notna() & (d["market_cap"] >= f["min_market_cap"])]
    if "pe_range" in f:
        lo, hi = f["pe_range"]
        d = d[d["pe_ttm"].notna() & (d["pe_ttm"] > lo) & (d["pe_ttm"] <= hi)]
    if "pb_max" in f:
        d = d[d["pb"].notna() & (d["pb"] > 0) & (d["pb"] <= f["pb_max"])]
    elif "pb" in factor_names:
        d = d[d["pb"].notna() & (d["pb"] > 0)]
    if "min_price" in f:
        d = d[d["price"] >= f["min_price"]]
    if "min_eps_ttm" in f:
        d = d[d["eps_ttm"].notna() & (d["eps_ttm"] >= f["min_eps_ttm"])]
    if f.get("require_cols"):
        d = d.dropna(subset=list(f["require_cols"]))
    return d


def normalize_panel_columns(df):
    """面板截面 → 补齐生产筛选所需的 amount / market_cap 列（返回副本）。"""
    d = df.copy()
    if "amount" not in d:
        d["amount"] = d["size"] * d["turnover"] / 100.0
    if "market_cap" not in d:
        d["market_cap"] = d["size"]
    return d


def apply_panel_filters(cs, rule):
    """研究面板截面 → 套用与生产完全相同的筛选。"""
    return apply_filters(normalize_panel_columns(cs), rule.filters, rule.factors)
