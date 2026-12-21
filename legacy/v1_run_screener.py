"""选股筛选器 v1 —— 主流程。

流水线：取数 -> 合并 -> 过滤 -> 因子打分 -> 输出候选池
运行：~/.local/share/venvs/quant/bin/python run_screener.py

注意：这是"当前时点"的横截面筛选，不是历史回测。
因子有效性验证（IC/IR + walk-forward）是下一步，见 README 或对话说明。
"""
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

# v1 已归档（证伪存档）。如需复跑：依赖仍在 screener/ 的 data_layer 与兼容 config shim
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "screener"))

from config import (
    FACTOR_WEIGHTS,
    FILTERS,
    LOWER_IS_BETTER,
    OUTPUT_DIR,
    REPORT_DATE,
    TOP_N,
)
from data_layer import get_spot, get_yjbb
from v1_factors import rank_score


def merge_universe(spot, yjbb):
    """按股票代码合并行情快照与业绩报表。"""
    s = spot.copy()
    y = yjbb.copy()
    s["代码"] = s["代码"].astype(str)
    y["股票代码"] = y["股票代码"].astype(str)
    df = s.merge(y, left_on="代码", right_on="股票代码", how="inner")
    df = df.rename(columns={
        "名称": "name",
        "最新价": "price",
        "成交额": "amount",
        "总市值": "market_cap",
        "换手率": "turnover",
        "市盈率-动态": "pe",
        "市净率": "pb",
        "净资产收益率": "roe",
        "销售毛利率": "gross_margin",
        "营业总收入-同比增长": "rev_growth",
        "净利润-同比增长": "profit_growth",
        "每股经营现金流量": "ocf_ps",
        "每股收益": "eps",
        "所处行业": "industry",
        "股票简称": "yjbb_name",
    })
    df["cash_quality"] = df["ocf_ps"] / df["eps"].where(df["eps"] > 0)
    # 股票简称以业绩报表为准（行情源名称可能截断或带 XD 前缀）
    df["name"] = df["yjbb_name"].fillna(df["name"])
    return df


def apply_filters(df):
    """逐层过滤并打印漏斗计数。"""
    f = FILTERS
    stages = [("合并后股票池", df)]
    if f["exclude_st"]:
        df = df[~df["name"].str.contains("ST|退", na=False)]
        stages.append(("剔除 ST/退市风险", df))
    if f["exclude_bj"]:
        df = df[df["代码"].str.startswith(("60", "00", "30", "68"))]
        stages.append(("剔除北交所", df))
    df = df[df["price"].notna() & (df["amount"] > 0)]
    stages.append(("剔除停牌/无成交", df))
    df = df[df["amount"] >= f["min_amount"]]
    stages.append((f"成交额 >= {f['min_amount']/1e8:.1f} 亿", df))
    df = df[df["market_cap"] >= f["min_market_cap"]]
    stages.append((f"总市值 >= {f['min_market_cap']/1e8:.0f} 亿", df))
    lo, hi = f["pe_range"]
    df = df[df["pe"].notna() & (df["pe"] > lo) & (df["pe"] <= hi)]
    stages.append((f"0 < PE <= {hi:.0f}（剔除亏损）", df))
    df = df[df["pb"].notna() & (df["pb"] > 0) & (df["pb"] <= f["pb_max"])]
    stages.append((f"0 < PB <= {f['pb_max']:.0f}", df))
    df = df[df["roe"] >= f["min_roe"]]
    stages.append((f"三季报 ROE >= {f['min_roe']:.0f}%", df))
    factor_cols = list(FACTOR_WEIGHTS)
    df = df.dropna(subset=factor_cols)
    stages.append(("因子数据完整", df))
    print("\n==== 过滤漏斗 ====")
    for label, d in stages:
        print(f"{label:<24} {len(d):>6} 只")
    return df


def main():
    spot, spot_meta = get_spot()
    yjbb, yjbb_meta = get_yjbb()

    df = merge_universe(spot, yjbb)
    df = apply_filters(df)
    if df.empty:
        print("过滤后无标的，请放宽阈值")
        sys.exit(1)

    scores = rank_score(df, FACTOR_WEIGHTS, LOWER_IS_BETTER)
    df = pd.concat([df, scores], axis=1).sort_values("composite", ascending=False)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y%m%d")
    out_cols = {
        "代码": "代码", "name": "名称", "industry": "行业", "price": "最新价",
        "market_cap": "总市值", "pe": "PE", "pb": "PB",
        "roe": "ROE三季报%", "rev_growth": "营收同比%", "profit_growth": "净利同比%",
        "gross_margin": "毛利率%", "cash_quality": "现金含量",
        "turnover": "换手率%", "composite": "综合得分",
    }
    export = df[list(out_cols)].rename(columns=out_cols).copy()
    export["总市值"] = (export["总市值"] / 1e8).round(1)
    export = export.round({"最新价": 2, "PE": 1, "PB": 2, "ROE三季报%": 2,
                           "营收同比%": 1, "净利同比%": 1, "毛利率%": 1,
                           "现金含量": 2, "换手率%": 2, "综合得分": 4})
    export.insert(0, "排名", range(1, len(export) + 1))

    top_path = OUTPUT_DIR / f"candidates_top{TOP_N}_{today}.csv"
    full_path = OUTPUT_DIR / f"universe_scored_{today}.csv"
    export.head(TOP_N).to_csv(top_path, index=False, encoding="utf-8-sig")
    export.to_csv(full_path, index=False, encoding="utf-8-sig")

    print("\n==== 数据来源与时点 ====")
    print(f"行情快照: {spot_meta['source']}，取数时间 {spot_meta['fetched_at']}")
    print(f"业绩报表: {yjbb_meta['source']}，取数时间 {yjbb_meta['fetched_at']}")
    print(f"\n==== Top {TOP_N} 候选（综合得分前 20 展示）====")
    print(export.head(20).to_string(index=False))
    print(f"\n==== Top {TOP_N} 行业分布 ====")
    print(export.head(TOP_N)["行业"].value_counts().head(12).to_string())
    print(f"\n[输出] 候选池: {top_path}")
    print(f"[输出] 全池打分: {full_path}")


if __name__ == "__main__":
    main()