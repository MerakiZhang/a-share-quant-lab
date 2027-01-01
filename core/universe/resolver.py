"""池子解析：按 PoolDef 生成当前成分清单并存档快照。"""
from datetime import date

import pandas as pd

from core.config import paths
from core import data as D
from core.schema import load_pool


def _constituents_union(indices):
    frames = [D.get_constituents(i) for i in indices]
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset="code")
    return df[["code", "name"]]


def _listing_dates(max_age_days=30):
    """沪深交易所上市日期（次新过滤用）。

    缓存 30 天；接口失败时回退过期缓存（防池快照漂移，2026-12-20 曾因此 3073→3137）。
    彻底不可得时返回 None 并告警。
    """
    import time

    import akshare as ak
    cache = paths.current().data / "universe" / "listing_dates.parquet"
    if cache.exists() and time.time() - cache.stat().st_mtime < max_age_days * 86400:
        return pd.read_parquet(cache).set_index("code")["上市日期"]
    try:
        sh = ak.stock_info_sh_name_code(symbol="主板A股")
        sz = ak.stock_info_sz_name_code(symbol="A股列表")
        frames = []
        # 沪市两分支必须硬断言列名（2027-01-01 审计）：原实现用 `if "上市日期" in cols`
        # 静默跳过，上游列名一变就会**丢光整个沪主板 + 科创板**的上市日期，
        # 随后 listed_lt_1y 的 notna() 把这些股票全部剔出池子——池子静默缩水。
        for df_, board in ((sh, "沪市主板"), (ak.stock_info_sh_name_code(symbol="科创板"), "科创板")):
            missing = [c for c in ("证券代码", "上市日期") if c not in df_.columns]
            if missing:
                raise ValueError(f"[universe] {board}上市日期接口缺少列 {missing}"
                                 f"（实际列：{list(df_.columns)[:8]}）——拒绝写缓存，避免池静默缩水")
            frames.append(df_[["证券代码", "上市日期"]].rename(columns={"证券代码": "code"}))
        col = "A股上市日期" if "A股上市日期" in sz.columns else "上市日期"
        codecol = "A股代码" if "A股代码" in sz.columns else "证券代码"
        frames.append(sz[[codecol, col]].rename(columns={codecol: "code", col: "上市日期"}))
        ld = pd.concat(frames, ignore_index=True)
        ld["code"] = ld["code"].astype(str)
        ld["上市日期"] = pd.to_datetime(ld["上市日期"], errors="coerce")
        ld = ld.drop_duplicates(subset="code")
        cache.parent.mkdir(parents=True, exist_ok=True)
        ld.to_parquet(cache, index=False)
        return ld.set_index("code")["上市日期"]
    except Exception as e:
        if cache.exists():
            print(f"[universe] 上市日期接口失败（{type(e).__name__}），回退过期缓存防池漂移", flush=True)
            return pd.read_parquet(cache).set_index("code")["上市日期"]
        print(f"[universe] 上市日期接口不可用（{type(e).__name__}）且无缓存，次新过滤跳过并明示", flush=True)
        return None


def resolve(pool_id, save=True):
    pdef = load_pool(pool_id)
    u = pdef.universe
    if u.get("base") == "index_constituents":
        df = _constituents_union(u["indices"])
    elif u.get("base") == "all_a":
        spot, _ = D.get_spot()
        df = spot[["代码", "名称"]].rename(columns={"代码": "code", "名称": "name"})
        df["code"] = df["code"].astype(str)
        excl = u.get("exclude", [])
        if "constituents_300_500" in excl:
            big = set(_constituents_union(["000300", "000905"])["code"])
            df = df[~df["code"].isin(big)]
        if "bj" in excl:
            df = df[df["code"].str.startswith(("60", "00", "30", "68"))]
        if "st" in excl:
            df = df[~df["name"].str.contains("ST|退", na=False)]
        if "price_lt_2" in excl:
            px = spot.set_index(spot["代码"].astype(str))["最新价"]
            df = df[pd.to_numeric(df["code"].map(px), errors="coerce") >= 2]
        if "listed_lt_1y" in excl:
            ld = _listing_dates()
            if ld is not None:
                cutoff = pd.Timestamp(date.today()) - pd.DateOffset(years=1)
                listed = df["code"].map(ld)
                df = df[listed.notna() & (listed <= cutoff)]
        f = u.get("filters", {})
        s = spot.copy()
        s["代码"] = s["代码"].astype(str)
        s = s.set_index("代码")
        if "min_amount" in f:
            df = df[pd.to_numeric(df["code"].map(s["成交额"]), errors="coerce") >= f["min_amount"]]
        if "min_cap" in f:
            df = df[pd.to_numeric(df["code"].map(s["总市值"]), errors="coerce") >= f["min_cap"]]
        df = df.reset_index(drop=True)
    else:
        raise ValueError(f"未知 universe base: {u.get('base')}")
    if save:
        p = D.universe_path(pool_id, date.today().isoformat())
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p, index=False)
    print(f"[universe:{pool_id}] {len(df)} 只", flush=True)
    return df