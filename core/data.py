"""统一数据仓库 + akshare 多源封装 + 增量拉取调度。

仓库布局（按代码共享，跨池复用）：
  data/market/{code}/{raw,hfq,hfq_tax}.parquet
  data/fundamentals/{yjbb,fhps}_{date}.parquet, dividends.parquet
  data/index/{code}.parquet, constituents_{index}.parquet
  data/spot/spot.parquet(+meta)
  data/universe/{pool}/{date}.parquet
  data/panels/{pool}/panel.parquet
"""
import json
import time
from datetime import datetime
from pathlib import Path

import akshare as ak
import pandas as pd
from akshare.utils.http import Push2RateLimitError

from core.schema import DATA

THROTTLE = 0.35


# ---------- 路径 ----------
def market_path(code, kind):
    return DATA / "market" / code / f"{kind}.parquet"


def fundamental_path(name):
    return DATA / "fundamentals" / f"{name}.parquet"


def index_path(code):
    return DATA / "index" / f"{code}.parquet"


def universe_path(pool_id, date=None):
    d = DATA / "universe" / pool_id
    if date:
        return d / f"{date}.parquet"
    files = sorted(d.glob("*.parquet"))
    return files[-1] if files else None


def panel_path(pool_id):
    return DATA / "panels" / pool_id / "panel.parquet"


# ---------- 重试 ----------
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


def get_spot(max_age_hours=12):
    p, m = DATA / "spot" / "spot.parquet", DATA / "spot" / "spot.meta.json"
    if p.exists() and m.exists():
        meta = json.loads(m.read_text(encoding="utf-8"))
        if time.time() - meta["ts"] < max_age_hours * 3600:
            return pd.read_parquet(p), meta
    try:
        df = ak.stock_zh_a_spot_em()
        source = "akshare stock_zh_a_spot_em（东财，PE动态口径）"
    except Push2RateLimitError:
        print("[数据] 东财限流，降级腾讯快照（PE TTM口径）", flush=True)
        df = _fetch_spot_tx()
        source = "akshare stock_zh_a_spot_tx（腾讯，PE TTM口径）"
    _require_cols(df, ["代码", "名称", "最新价", "成交额", "总市值", "市盈率-动态", "市净率"], "行情快照")
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    meta = {"ts": time.time(), "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "source": source, "rows": len(df)}
    m.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return df, meta


# ---------- 财报 / 分红 / 指数 / 成分 ----------
def get_yjbb(date, max_age_hours=24 * 7):
    p = fundamental_path(f"yjbb_{date}")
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
    p = fundamental_path(f"fhps_{date}")
    if p.exists():
        return pd.read_parquet(p)
    df = fetch_retry(ak.stock_fhps_em, date=date)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    time.sleep(1.0)
    return df


def get_index(code, start="20180101", end=None):
    """指数日线：sina 价格 / csindex 官网（支持全收益 H 代码）。"""
    p = index_path(code)
    if p.exists():
        return pd.read_parquet(p)
    end = end or datetime.now().strftime("%Y%m%d")
    if code.upper().startswith("H") or code in ("932000", "000852"):
        df = fetch_retry(ak.index_hist_csindex, symbol=code, start_date=start, end_date=end)
    else:
        df = fetch_retry(ak.index_zh_daily_sina, symbol=("sh" if code.startswith(("0", "8")) else "sz") + code)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


def get_constituents(index_code, max_age_days=90):
    p = index_path(f"constituents_{index_code}")
    if p.exists() and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return pd.read_parquet(p)
    df = fetch_retry(ak.index_stock_cons_csindex, symbol=index_code)
    df = df[["成分券代码", "成分券名称"]].rename(columns={"成分券代码": "code", "成分券名称": "name"})
    df["code"] = df["code"].astype(str)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


# ---------- 日线（腾讯→东财降级，仓库增量） ----------
def _tx_symbol(code):
    return ("sh" if code.startswith(("60", "68")) else "sz") + code


def fetch_hist(code, kind, start="20180101", end=None):
    """kind: raw(不复权,仅收盘/换手) | hfq(完整OHLCV) | hfq_tax(由hfq+分红构建)"""
    p = market_path(code, kind)
    if p.exists():
        return pd.read_parquet(p)
    end = end or datetime.now().strftime("%Y%m%d")
    adjust = "" if kind == "raw" else "hfq"
    try:
        df = fetch_retry(ak.stock_zh_a_hist_tx, symbol=_tx_symbol(code),
                         start_date=start, end_date=end, adjust=adjust)
        df = df.rename(columns={"date": "日期", "close": "收盘", "turnover": "换手率"})
        df["日期"] = pd.to_datetime(df["日期"])
        df["换手率"] = pd.to_numeric(df["换手率"], errors="coerce") * 100
        if kind == "raw":
            df = df[["日期", "收盘", "换手率"]]
    except Exception:
        df = fetch_retry(ak.stock_zh_a_hist_em, symbol=code, period="daily",
                         start_date=start, end_date=end, adjust=adjust)
        df["日期"] = pd.to_datetime(df["日期"])
        if kind == "raw":
            df = df[["日期", "收盘", "换手率"]]
    p.parent.mkdir(parents=True, exist_ok=True)
    if kind != "raw":
        df = df.rename(columns={"日期": "date", "收盘": "close", "换手率": "turnover"})
        df = df[["date", "open", "high", "low", "close", "volume"]]
    df.to_parquet(p, index=False)
    time.sleep(THROTTLE)
    return df


def incremental_fetch(codes, kinds=("raw", "hfq"), log=None, workers=1):
    """只拉仓库缺失的 (code, kind)，断点续传。workers>1 时分块并发+自适应调速。"""
    todo = [(c, k) for c in codes for k in kinds if not market_path(c, k).exists()]
    print(f"[增量拉取] 需求 {len(codes)*len(kinds)}，已有 {len(codes)*len(kinds)-len(todo)}，待拉 {len(todo)}，并发 {workers}", flush=True)
    failed = []
    if workers <= 1:
        for i, (c, k) in enumerate(todo):
            try:
                fetch_hist(c, k)
            except Exception as e:
                failed.append({"code": c, "kind": k, "error": str(e)[:120]})
                print(f"[失败] {c}/{k}: {e}", flush=True)
            if (i + 1) % 50 == 0:
                print(f"[进度] {i+1}/{len(todo)}，失败 {len(failed)}", flush=True)
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        done = 0
        cur_workers = workers
        for start in range(0, len(todo), 200):
            chunk = todo[start:start + 200]
            chunk_failed = 0
            with ThreadPoolExecutor(max_workers=cur_workers) as ex:
                futs = {ex.submit(fetch_hist, c, k): (c, k) for c, k in chunk}
                for fut in as_completed(futs):
                    c, k = futs[fut]
                    try:
                        fut.result()
                    except Exception as e:
                        chunk_failed += 1
                        failed.append({"code": c, "kind": k, "error": str(e)[:120]})
            done += len(chunk)
            rate = chunk_failed / len(chunk)
            if rate > 0.10:
                cur_workers = max(1, cur_workers // 2)
                print(f"[调速] 失败率 {rate*100:.0f}%，并发降至 {cur_workers}", flush=True)
            elif rate == 0 and cur_workers < workers:
                cur_workers += 1
            print(f"[进度] {done}/{len(todo)}，累计失败 {len(failed)}，并发 {cur_workers}", flush=True)
            if log:
                Path(log).write_text(json.dumps({"done": done, "total": len(todo), "failed": failed[-50:]}, ensure_ascii=False))
    if log:
        Path(log).write_text(json.dumps({"done": len(todo), "total": len(todo), "failed": failed}, ensure_ascii=False))
    print(f"[增量拉取] 完成，失败 {len(failed)}", flush=True)
    return failed


def load_bars(codes, kind="hfq"):
    bars = {}
    for c in codes:
        p = market_path(c, kind)
        if not p.exists():
            continue
        df = pd.read_parquet(p)
        if kind == "raw":
            bars[c] = df
        else:
            df = df.rename(columns=str.lower)
            if len(df) >= 100:
                bars[c] = df[["date", "open", "high", "low", "close", "volume"]]
    return bars


def trading_calendar(bars):
    all_dates = set()
    for df in bars.values():
        all_dates.update(df["date"].tolist())
    return pd.DatetimeIndex(sorted(all_dates))