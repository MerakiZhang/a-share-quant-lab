"""分红入账：除息前持有即享派息，按 10% 扣税，幂等。

口径说明：红利税统一按 10% 简化处理（与 hfq_tax 一致），未区分持股期
20%/10%/0%——已知遗留项，改动需重过回测。
"""
from datetime import date

import pandas as pd

from core import data as D

DIV_TAX = 0.10


def infer_since_date(state):
    """旧状态/迁移状态缺 holdings_since 时的推断持有起始日（用于分红资格判断）。"""
    lr = state.get("last_rebalance")
    if lr and len(str(lr)) == 7:
        return f"{lr}-01"
    created = str(state.get("created", ""))[:10]
    return created or date.today().isoformat()


def credit_dividends(state, today=None):
    """持仓除息入账：除息日之前已持有（holdings_since < ex_date）即享派息，按 10% 扣税。

    幂等：以 state["dividends_marked_through"] 记录已处理到的日期。
    修复"模拟盘 NAV 不计分红、熔断基准 hfq 含分红"的口径不对称。
    """
    today_d = today or date.today()
    if not isinstance(today_d, date):
        today_d = pd.Timestamp(today_d).date()
    through = state.get("dividends_marked_through")
    if through == today_d.isoformat():
        return []
    p = D.fundamental_path("dividends")
    holdings = state.get("holdings") or {}
    if not holdings:
        state["dividends_marked_through"] = today_d.isoformat()  # 无持仓无可入账，推进无害
        return []
    if not p.exists():
        # 事件库缺失时**不得推进** marked_through（2027-01-01 审计）：一旦推进，
        # 之后补齐数据也再不会命中窗口，该持仓的分红将永久漏记。
        print("[分红] 除息事件库不存在，跳过入账且不推进标记（避免补齐后永久漏记）", flush=True)
        return []
    div = pd.read_parquet(p)
    div["ex_date"] = pd.to_datetime(div["ex_date"])
    div["代码"] = div["代码"].astype(str)
    marked = pd.Timestamp(through) if through else pd.Timestamp("1990-01-01")
    end = pd.Timestamp(today_d)
    since = state.get("holdings_since", {})
    credits = []
    for c, sh in holdings.items():
        # 旧状态缺 holdings_since 时按 last_rebalance/created 推断，而非静默跳过导致永久漏记
        since_s = since.get(c) or infer_since_date(state)
        rows = div[(div["代码"] == c) & (div["ex_date"] > marked) & (div["ex_date"] <= end)
                   & (div["ex_date"] > pd.Timestamp(since_s))]
        for _, r in rows.iterrows():
            gross = sh * float(r["dps"])
            tax = gross * DIV_TAX
            net = gross - tax
            state["cash"] += net
            credits.append({"date": str(r["ex_date"].date()), "code": c, "dps": float(r["dps"]),
                            "shares": int(sh), "tax": round(tax, 2), "net": round(net, 2)})
    state["dividends_marked_through"] = today_d.isoformat()
    if credits:
        state.setdefault("dividends", []).extend(credits)
    return credits
