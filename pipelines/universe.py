"""池子解析：按 PoolDef 生成当前成分清单并存档快照。"""
from datetime import date

import pandas as pd

from core import data as D
from core.schema import load_pool


def _constituents_union(indices):
    frames = [D.get_constituents(i) for i in indices]
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset="code")
    return df[["code", "name"]]


def _listing_dates():
    """沪深交易所上市日期（次新过滤用）；不可得时返回 None 并告警。"""
    import akshare as ak
    try:
        sh = ak.stock_info_sh_name_code(symbol="主板A股")
        sz = ak.stock_info_sz_name_code(symbol="A股列表")
        frames = []
        if "上市日期" in sh.columns:
            frames.append(sh[["证券代码", "上市日期"]].rename(columns={"证券代码": "code"}))
        kc = ak.stock_info_sh_name_code(symbol="科创板")
        if "上市日期" in kc.columns:
            frames.append(kc[["证券代码", "上市日期"]].rename(columns={"证券代码": "code"}))
        col = "A股上市日期" if "A股上市日期" in sz.columns else "上市日期"
        codecol = "A股代码" if "A股代码" in sz.columns else "证券代码"
        frames.append(sz[[codecol, col]].rename(columns={codecol: "code", col: "上市日期"}))
        ld = pd.concat(frames, ignore_index=True)
        ld["code"] = ld["code"].astype(str)
        ld["上市日期"] = pd.to_datetime(ld["上市日期"], errors="coerce")
        return ld.drop_duplicates(subset="code").set_index("code")["上市日期"]
    except Exception as e:
        print(f"[universe] 上市日期接口不可用（{type(e).__name__}），次新过滤跳过并明示", flush=True)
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