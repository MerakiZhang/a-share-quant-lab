"""外部数据源适配（akshare）：取数、重试、字段断言与源降级。

职责边界：本模块是**唯一**直接依赖 akshare 的地方。
写盘一律通过 `store` 模块属性，缓存策略（新鲜度/回退）也在此收口。

源降级策略：
- 行情快照：东财 →（限流）→ 腾讯
- 日线：腾讯 →（异常）→ 东财
- 关键拉取（快照/业绩报表/分红方案/日线）必须过字段断言，缺列即报错而非静默写入。
"""
import json
import time
from datetime import datetime

import akshare as ak
import pandas as pd
from akshare.utils.http import Push2RateLimitError

from core.config import paths
from core.data import store

THROTTLE = 0.35


# ---------- 重试与断言 ----------
def fetch_retry(fn, *args, tries=3, **kwargs):
    for i in range(tries):
        try:
            return fn(*args, **kwargs)
        except Push2RateLimitError:
            print(f"[限流] 等待300s重试 ({i+1}/{tries})", flush=True)
            time.sleep(300)
        except Exception as e:
            print(f"[重试 {i+1}/{tries}] {type(e).__name__}: {e}", flush=True)
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"请求失败: {fn.__name__} {args}")


def _require_cols(df, cols, name):
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"[数据断言] {name} 缺少列 {missing}（接口可能变更）")


# ---------- 快照（东财→腾讯降级） ----------
def _fetch_spot_tx():
    raw = ak.stock_zh_a_spot_tx()
    return pd.DataFrame({
        "代码": raw["code"].str[2:], "名称": raw["name"],
        "最新价": pd.to_numeric(raw["zxj"], errors="coerce"),
        "成交额": pd.to_numeric(raw["turnover"], errors="coerce") * 1e4,
        "总市值": pd.to_numeric(raw["zsz"], errors="coerce") * 1e8,
        "换手率": pd.to_numeric(raw["hsl"], errors="coerce"),
        "市盈率-动态": pd.to_numeric(raw["pe_ttm"], errors="coerce"),
        "市净率": pd.to_numeric(raw["pn"], errors="coerce"),
    })


def get_spot(max_age_hours=12, force=False):
    p = paths.current().data / "spot" / "spot.parquet"
    m = paths.current().data / "spot" / "spot.meta.json"
    cache_ok = p.exists() and m.exists()
    if cache_ok and not force:
        meta = json.loads(m.read_text(encoding="utf-8"))
        if time.time() - meta["ts"] < max_age_hours * 3600:
            return pd.read_parquet(p), meta
    try:
        try:
            df = ak.stock_zh_a_spot_em()
            source = "akshare stock_zh_a_spot_em（东财，PE动态口径）"
        except Push2RateLimitError:
            print("[数据] 东财限流，降级腾讯快照（PE TTM口径）", flush=True)
            df = _fetch_spot_tx()
            source = "akshare stock_zh_a_spot_tx（腾讯，PE TTM口径）"
    except Exception as e:
        if cache_ok:  # 强制刷新失败（网络抖动等）→ 回退现有缓存，不中断 run_daily
            meta = json.loads(m.read_text(encoding="utf-8"))
            print(f"[数据] 快照刷新失败（{type(e).__name__}: {str(e)[:60]}）→ 回退缓存"
                  f"（{meta.get('fetched_at')}）", flush=True)
            return pd.read_parquet(p), meta
        raise
    # 字段断言必须在回退**之外**（2027-01-01 审计）：data-warehouse 规格要求关键拉取
    # 断言失败 MUST 抛出明确错误。旧实现把断言放在 try 内，接口改列名时会被
    # except Exception 吞掉并回退缓存——每次调用都失败、每次都回退，系统无限期
    # 跑在陈旧快照上，且调用方拿到的 meta 仍是旧的，故障被降级成长期静默降级。
    _require_cols(df, ["代码", "名称", "最新价", "成交额", "总市值", "换手率",
                       "市盈率-动态", "市净率"], "行情快照")
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    meta = {"ts": time.time(), "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "source": source, "rows": len(df)}
    m.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return df, meta


# ---------- 财报 / 分红 / 指数 / 成分 ----------
def get_yjbb(date, max_age_hours=24 * 7):
    p = store.fundamental_path(f"yjbb_{date}")
    if p.exists() and time.time() - p.stat().st_mtime < max_age_hours * 3600:
        return pd.read_parquet(p)
    df = fetch_retry(ak.stock_yjbb_em, date=date)
    _require_cols(df, ["股票代码", "股票简称", "每股收益", "每股净资产", "每股经营现金流量",
                       "净资产收益率", "营业总收入-同比增长", "净利润-同比增长", "销售毛利率", "所处行业"], "业绩报表")
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    time.sleep(1.0)
    return df


def get_fhps(date):
    p = store.fundamental_path(f"fhps_{date}")
    if p.exists():
        return pd.read_parquet(p)
    df = fetch_fhps_raw(date)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    time.sleep(1.0)
    return df


def fetch_fhps_raw(date):
    """取分红方案原始数据（不落缓存），供 updater 重建除息事件库。"""
    df = fetch_retry(ak.stock_fhps_em, date=date)
    _require_cols(df, ["代码", "名称", "现金分红-现金分红比例", "除权除息日", "方案进度", "股权登记日"], "分红方案")
    return df


def fetch_listing_dates():
    """沪深交易所上市日期（次新过滤用）。返回 code / 上市日期 两列 DataFrame。

    沪市两分支**硬断言列名**（2027-01-01 审计）：原实现在 resolver 里用
    `if "上市日期" in cols` 静默跳过，上游列名一变就会丢光整个沪主板 + 科创板，
    随后次新过滤的 notna() 把这些股票全部剔出池子——池子静默缩水。
    """
    frames = []
    for symbol, board in (("主板A股", "沪市主板"), ("科创板", "科创板")):
        df_ = fetch_retry(ak.stock_info_sh_name_code, symbol=symbol)
        missing = [c for c in ("证券代码", "上市日期") if c not in df_.columns]
        if missing:
            raise ValueError(f"[universe] {board}上市日期接口缺少列 {missing}"
                             f"（实际列：{list(df_.columns)[:8]}）——拒绝写缓存，避免池静默缩水")
        frames.append(df_[["证券代码", "上市日期"]].rename(columns={"证券代码": "code"}))
    sz = fetch_retry(ak.stock_info_sz_name_code, symbol="A股列表")
    col = "A股上市日期" if "A股上市日期" in sz.columns else "上市日期"
    codecol = "A股代码" if "A股代码" in sz.columns else "证券代码"
    frames.append(sz[[codecol, col]].rename(columns={codecol: "code", col: "上市日期"}))
    ld = pd.concat(frames, ignore_index=True)
    ld["code"] = ld["code"].astype(str)
    ld["上市日期"] = pd.to_datetime(ld["上市日期"], errors="coerce")
    return ld.drop_duplicates(subset="code")


def fetch_trade_calendar_raw():
    """交易所交易日历原始数据（新浪），供 calendar 模块建前瞻缓存。"""
    return fetch_retry(ak.calendar_trade_date_hist_sina)


def fetch_index_csindex(code, start, end):
    return fetch_retry(ak.index_hist_csindex, symbol=code, start_date=start, end_date=end)


def fetch_index_sina(code):
    return fetch_retry(ak.index_zh_daily_sina,
                       symbol=("sh" if code.startswith(("0", "8")) else "sz") + code)


def get_index(code, start="20180101", end=None):
    """指数日线：sina 价格 / csindex 官网（支持全收益 H 代码）。"""
    p = store.index_path(code)
    if p.exists():
        return pd.read_parquet(p)
    end = end or datetime.now().strftime("%Y%m%d")
    if code.upper().startswith("H") or code in ("932000", "000852"):
        df = fetch_index_csindex(code, start, end)
    else:
        df = fetch_index_sina(code)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


def get_constituents(index_code, max_age_days=90):
    p = store.index_path(f"constituents_{index_code}")
    if p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return pd.read_parquet(p)
    df = fetch_retry(ak.index_stock_cons_csindex, symbol=index_code)
    df = df[["成分券代码", "成分券名称"]].rename(columns={"成分券代码": "code", "成分券名称": "name"})
    df["code"] = df["code"].astype(str)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


# ---------- 日线（腾讯→东财降级） ----------
def _tx_symbol(code):
    return ("sh" if code.startswith(("60", "68")) else "sz") + code


def _fetch_hist_range(code, kind, start, end):
    """按日期区间取日线并归一化列名。raw: 日期/收盘/换手率；hfq: date/OHLCV。"""
    adjust = "" if kind == "raw" else "hfq"
    try:
        df = fetch_retry(ak.stock_zh_a_hist_tx, symbol=_tx_symbol(code),
                         start_date=start, end_date=end, adjust=adjust)
        df = df.rename(columns={"date": "日期", "close": "收盘", "turnover": "换手率"})
        df["日期"] = pd.to_datetime(df["日期"])
        df["换手率"] = pd.to_numeric(df["换手率"], errors="coerce") * 100  # 腾讯为小数
    except Exception:
        df = fetch_retry(ak.stock_zh_a_hist_em, symbol=code, period="daily",
                         start_date=start, end_date=end, adjust=adjust)
        df = df.rename(columns={"开盘": "open", "最高": "high", "最低": "low",
                                "收盘": "close", "成交量": "volume", "换手率": "turnover"})
        df["日期"] = pd.to_datetime(df["日期"])  # 东财换手率已是百分数
        # 成交量单位对齐（2027-01-01 审计）：东财「成交量」单位是**手**，腾讯路径由
        # akshare 换算成**股**（其 _tx_volume_multiplier 对 688/689 以外乘 100）。
        # 东财侧 akshare 不做换算，若直接当股用，amount 与流通市值代理会小 100 倍，
        # 且不会变 NaN，会静默通过 min_amount / min_market_cap 筛选。
        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce") * 100
    if kind == "raw":
        df = df.rename(columns={"date": "日期", "close": "收盘", "turnover": "换手率"})
        _require_cols(df, ["日期", "收盘", "换手率"], "未复权日线")
        return df[["日期", "收盘", "换手率"]]
    df = df.rename(columns={"日期": "date", "收盘": "close"})
    _require_cols(df, ["date", "open", "high", "low", "close", "volume"], "后复权日线")
    return df[["date", "open", "high", "low", "close", "volume"]]


def fetch_hist(code, kind, start="20180101", end=None):
    """kind: raw(不复权,仅收盘/换手) | hfq(完整OHLCV)

    注意：hfq_tax **不在此抓取**——它由 `pipelines/build_tax_bars.py` 用 hfq + 除息
    事件构建。若在此抓取会把未扣税的 hfq 写到 hfq_tax.parquet，产出错误的回测数据
    （2027-01-01 审计），故直接拒绝。
    """
    if kind not in ("raw", "hfq"):
        raise ValueError(f"fetch_hist 不支持 kind={kind!r}（仅 raw/hfq；"
                         f"hfq_tax 须由 pipelines/build_tax_bars.py 构建）")
    p = store.market_path(code, kind)
    if p.exists():
        return pd.read_parquet(p)
    end = end or datetime.now().strftime("%Y%m%d")
    df = _fetch_hist_range(code, kind, start, end)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    time.sleep(THROTTLE)
    return df
