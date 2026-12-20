"""数据层：akshare 取数 + parquet 本地缓存 + 限流容错。

原则：
1. 所有原始数据落地缓存，重复运行不重复请求（东财接口有 IP 限流）。
2. 每次取数记录来源与时间戳，结果可追溯。
3. 行情接口被限流时抛出明确异常，由主流程决定降级或等待。
"""
import json
import time
from datetime import datetime

import akshare as ak
import pandas as pd
from akshare.utils.http import Push2RateLimitError

from config import CACHE_DIR, REPORT_DATE


def _cache_paths(name):
    return CACHE_DIR / f"{name}.parquet", CACHE_DIR / f"{name}.meta.json"


def _load_cache(name, max_age_hours):
    p, m = _cache_paths(name)
    if p.exists() and m.exists():
        meta = json.loads(m.read_text(encoding="utf-8"))
        if time.time() - meta["ts"] < max_age_hours * 3600:
            return pd.read_parquet(p), meta
    return None, None


def _save_cache(name, df, source):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p, m = _cache_paths(name)
    df.to_parquet(p, index=False)
    meta = {
        "ts": time.time(),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "rows": len(df),
    }
    m.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _fetch_spot_tx():
    """腾讯快照备用源：字段归一化到东财口径。

    腾讯原始单位：zsz/ltsz 亿元、turnover 万元；pe_ttm 为滚动市盈率。
    """
    raw = ak.stock_zh_a_spot_tx()
    df = pd.DataFrame({
        "代码": raw["code"].str[2:],
        "名称": raw["name"],
        "最新价": pd.to_numeric(raw["zxj"], errors="coerce"),
        "成交额": pd.to_numeric(raw["turnover"], errors="coerce") * 1e4,
        "总市值": pd.to_numeric(raw["zsz"], errors="coerce") * 1e8,
        "换手率": pd.to_numeric(raw["hsl"], errors="coerce"),
        "市盈率-动态": pd.to_numeric(raw["pe_ttm"], errors="coerce"),
        "市净率": pd.to_numeric(raw["pn"], errors="coerce"),
    })
    return df


def _require_cols(df, cols, name):
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"[数据断言] {name} 缺少必需列 {missing}（akshare 接口可能已变更，请核对版本）")


def get_spot(max_age_hours=12):
    """全市场快照：首选东财，限流时自动降级腾讯。

    非交易日取到的是最近收盘数据。
    """
    df, meta = _load_cache("spot", max_age_hours)
    if df is not None:
        print(f"[数据] 全市场快照命中缓存（{meta['fetched_at']}，{meta['rows']} 行）")
        return df, meta
    try:
        df = ak.stock_zh_a_spot_em()
        source = "akshare stock_zh_a_spot_em（东方财富快照，PE 为动态口径）"
    except Push2RateLimitError:
        print("[数据] 东财行情接口限流，降级使用腾讯快照（PE 为 TTM 口径）")
        df = _fetch_spot_tx()
        source = "akshare stock_zh_a_spot_tx（腾讯快照，PE 为 TTM 口径）"
    meta = _save_cache("spot", df, source)
    _require_cols(df, ["代码", "名称", "最新价", "成交额", "总市值", "市盈率-动态", "市净率"], "行情快照")
    print(f"[数据] 全市场快照已取数：{len(df)} 行")
    return df, meta


def get_yjbb(date=REPORT_DATE, max_age_hours=24 * 7):
    """全市场业绩报表（东财 datacenter）：ROE/增速/毛利率/现金流，一次请求拿全市场。"""
    name = f"yjbb_{date}"
    df, meta = _load_cache(name, max_age_hours)
    if df is not None:
        print(f"[数据] 业绩报表命中缓存（{meta['fetched_at']}，{meta['rows']} 行）")
        return df, meta
    df = ak.stock_yjbb_em(date=date)
    meta = _save_cache(
        name, df, f"akshare stock_yjbb_em（东方财富数据中心，财报期 {date}）"
    )
    _require_cols(df, ["股票代码", "股票简称", "每股收益", "每股净资产", "每股经营现金流量",
                       "净资产收益率", "营业总收入-同比增长", "净利润-同比增长", "销售毛利率", "所处行业"], "业绩报表")
    print(f"[数据] 业绩报表已取数：{len(df)} 行（财报期 {date}）")
    return df, meta