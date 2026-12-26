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


def get_spot(max_age_hours=12, force=False):
    p, m = DATA / "spot" / "spot.parquet", DATA / "spot" / "spot.meta.json"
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
        _require_cols(df, ["代码", "名称", "最新价", "成交额", "总市值", "市盈率-动态", "市净率"], "行情快照")
    except Exception as e:
        if cache_ok:  # 强制刷新失败（网络抖动等）→ 回退现有缓存，不中断 run_daily
            meta = json.loads(m.read_text(encoding="utf-8"))
            print(f"[数据] 快照刷新失败（{type(e).__name__}: {str(e)[:60]}）→ 回退缓存"
                  f"（{meta.get('fetched_at')}）", flush=True)
            return pd.read_parquet(p), meta
        raise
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
    _require_cols(df, ["代码", "名称", "现金分红-现金分红比例", "除权除息日", "方案进度", "股权登记日"], "分红方案")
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


# ---------- 交易日历（前瞻缓存，调仓窗口判定用） ----------
def trade_calendar_path():
    return DATA / "calendar" / "trade_dates.parquet"


def update_trade_calendar(max_age_days=7, force=False):
    """刷新交易所交易日历缓存（akshare 新浪日历）。失败回退旧缓存，不抛异常。"""
    p = trade_calendar_path()
    if p.exists() and not force and time.time() - p.stat().st_mtime < max_age_days * 86400:
        return pd.read_parquet(p)
    try:
        df = fetch_retry(ak.calendar_trade_date_hist_sina)
        out = pd.DataFrame({"date": pd.to_datetime(df.iloc[:, 0])}).dropna().sort_values("date")
        p.parent.mkdir(parents=True, exist_ok=True)
        out.to_parquet(p, index=False)
        return out
    except Exception as e:
        if p.exists():
            print(f"[交易日历] 接口失败（{type(e).__name__}），回退缓存", flush=True)
            return pd.read_parquet(p)
        print(f"[交易日历] 接口失败且无缓存: {type(e).__name__}", flush=True)
        return None


def get_trade_calendar():
    p = trade_calendar_path()
    return pd.read_parquet(p)["date"] if p.exists() else None


# ---------- 日线（腾讯→东财降级，仓库增量） ----------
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
    if kind == "raw":
        df = df.rename(columns={"date": "日期", "close": "收盘", "turnover": "换手率"})
        _require_cols(df, ["日期", "收盘", "换手率"], "未复权日线")
        return df[["日期", "收盘", "换手率"]]
    df = df.rename(columns={"日期": "date", "收盘": "close"})
    _require_cols(df, ["date", "open", "high", "low", "close", "volume"], "后复权日线")
    return df[["date", "open", "high", "low", "close", "volume"]]


def fetch_hist(code, kind, start="20180101", end=None):
    """kind: raw(不复权,仅收盘/换手) | hfq(完整OHLCV) | hfq_tax(由hfq+分红构建)"""
    p = market_path(code, kind)
    if p.exists():
        return pd.read_parquet(p)
    end = end or datetime.now().strftime("%Y%m%d")
    df = _fetch_hist_range(code, kind, start, end)
    p.parent.mkdir(parents=True, exist_ok=True)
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


# ---------- 新鲜度检查 + 增量更新 ----------
def last_local_date(code, kind):
    p = market_path(code, kind)
    if not p.exists():
        return None
    dc = "日期" if kind == "raw" else "date"
    return pd.to_datetime(pd.read_parquet(p, columns=[dc])[dc]).max()


def check_freshness(codes, kinds=("raw", "hfq"), target_date=None):
    """只读检查：各 kind 的本地最新日期分布与落后 target 的数量。"""
    from collections import Counter
    rep = {}
    for k in kinds:
        dc = "日期" if k == "raw" else "date"
        cnt, stale = Counter(), []
        for c in codes:
            last = last_local_date(c, k)
            if last is None:
                cnt["missing"] += 1
                stale.append(c)
                continue
            cnt[str(last.date())] += 1
            if target_date is not None and last < pd.Timestamp(target_date):
                stale.append(c)
        rep[k] = {"top_last_dates": dict(cnt.most_common(5)),
                  "stale_count": len(stale), "stale_codes": stale}
    return rep


def update_hist(code, kind, target_date, overlap_days=10):
    """增量续尾到 target_date。

    安全机制：取回重叠窗口（last-overlap ~ target），与本地重叠日收盘价比对；
    偏差 > 0.01%（复权基准漂移/数据修订）或无重叠（长期停牌）→ 全量重拉。
    返回状态：fresh / updated / refetched / fetched_full / no_new。
    """
    p = market_path(code, kind)
    target = pd.Timestamp(target_date)
    if not p.exists():
        fetch_hist(code, kind, end=target.strftime("%Y%m%d"))
        return "fetched_full"
    dc = "日期" if kind == "raw" else "date"
    cc = "收盘" if kind == "raw" else "close"
    old = pd.read_parquet(p)
    old[dc] = pd.to_datetime(old[dc])
    last = old[dc].max()
    if last >= target:
        return "fresh"
    start = (last - pd.Timedelta(days=overlap_days)).strftime("%Y%m%d")
    new = _fetch_hist_range(code, kind, start, target.strftime("%Y%m%d"))
    if len(new) == 0:
        return "no_new"  # 区间无行情（停牌/退市）
    new[dc] = pd.to_datetime(new[dc])
    ov = new[new[dc] <= last]
    need_full = len(ov) == 0
    if not need_full:
        m = old.merge(ov, on=dc, suffixes=("_o", "_n"))
        denom = m[f"{cc}_o"].abs().clip(lower=1e-9)
        need_full = bool(((m[f"{cc}_o"] - m[f"{cc}_n"]).abs() / denom > 1e-4).any())
    if need_full:
        full = _fetch_hist_range(code, kind, "20180101", target.strftime("%Y%m%d"))
        full[dc] = pd.to_datetime(full[dc])
        full = full.drop_duplicates(subset=dc, keep="last").sort_values(dc)
        full.to_parquet(p, index=False)
        return "refetched"
    merged = pd.concat([old, new[new[dc] > last]], ignore_index=True)
    merged = merged.drop_duplicates(subset=dc, keep="last").sort_values(dc)
    merged.to_parquet(p, index=False)
    return "updated"


def update_market(codes, kinds=("raw", "hfq"), target_date=None, workers=5, log=None):
    """并发增量更新。返回 (状态统计, 各kind变更代码, 失败清单)。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    if target_date is None:
        idx = pd.read_parquet(index_path("000300"))
        col = "日期" if "日期" in idx.columns else "date"
        target_date = pd.to_datetime(idx[col]).max()
    target_date = pd.Timestamp(target_date)
    todo = []
    for c in codes:
        for k in kinds:
            last = last_local_date(c, k)
            if last is None or last < target_date:
                todo.append((c, k))
    print(f"[更新] 目标交易日 {target_date.date()}，需求 {len(codes)*len(kinds)}，待更新 {len(todo)}，并发 {workers}", flush=True)
    stats, changed, failed = {}, {k: [] for k in kinds}, []
    cur_workers = workers
    for start in range(0, len(todo), 200):
        chunk = todo[start:start + 200]
        chunk_failed = 0
        with ThreadPoolExecutor(max_workers=cur_workers) as ex:
            futs = {ex.submit(update_hist, c, k, target_date): (c, k) for c, k in chunk}
            for fut in as_completed(futs):
                c, k = futs[fut]
                try:
                    st = fut.result()
                    stats[st] = stats.get(st, 0) + 1
                    if st in ("updated", "refetched", "fetched_full"):
                        changed[k].append(c)
                except Exception as e:
                    chunk_failed += 1
                    failed.append({"code": c, "kind": k, "error": str(e)[:120]})
        rate = chunk_failed / len(chunk)
        if rate > 0.10:
            cur_workers = max(1, cur_workers // 2)
            print(f"[调速] 失败率 {rate*100:.0f}%，并发降至 {cur_workers}", flush=True)
        elif rate == 0 and cur_workers < workers:
            cur_workers += 1
        done = min(start + 200, len(todo))
        print(f"[进度] {done}/{len(todo)}，失败 {len(failed)}，状态 {stats}", flush=True)
        if log:
            Path(log).write_text(json.dumps(
                {"target": str(target_date.date()), "done": done, "total": len(todo),
                 "stats": stats, "failed": failed[-50:]}, ensure_ascii=False))
    print(f"[更新] 完成：{stats}，失败 {len(failed)}", flush=True)
    return stats, changed, failed


def update_index(code):
    """指数增量：csindex 续尾，sina 全量刷新（无日期参数）。"""
    p = index_path(code)
    if not p.exists():
        return get_index(code)
    old = pd.read_parquet(p)
    col = "日期" if "日期" in old.columns else "date"
    old[col] = pd.to_datetime(old[col])
    last = old[col].max()
    end = datetime.now().strftime("%Y%m%d")
    if code.upper().startswith("H") or code in ("932000", "000852"):
        new = fetch_retry(ak.index_hist_csindex, symbol=code,
                          start_date=(last - pd.Timedelta(days=7)).strftime("%Y%m%d"), end_date=end)
        new[col] = pd.to_datetime(new[col])
        merged = pd.concat([old, new[new[col] > last]], ignore_index=True)
        merged = merged.drop_duplicates(subset=col, keep="last").sort_values(col)
    else:
        merged = fetch_retry(ak.index_zh_daily_sina,
                             symbol=("sh" if code.startswith(("0", "8")) else "sz") + code)
        merged[col] = pd.to_datetime(merged[col])
    merged.to_parquet(p, index=False)
    return merged


def rebuild_dividends(refresh=()):
    """重拉指定财报期分红方案（refresh），汇总全部 fhps 重建 dividends.parquet。"""
    for q in refresh:
        df = fetch_retry(ak.stock_fhps_em, date=q)
        df.to_parquet(fundamental_path(f"fhps_{q}"), index=False)
        time.sleep(1.0)
    frames = [pd.read_parquet(p) for p in sorted(DATA.joinpath("fundamentals").glob("fhps_*.parquet"))]
    all_df = pd.concat(frames, ignore_index=True)
    all_df["代码"] = all_df["代码"].astype(str)
    div = all_df[["代码", "名称", "现金分红-现金分红比例", "除权除息日", "方案进度", "股权登记日"]].copy()
    div = div.rename(columns={"现金分红-现金分红比例": "dps10", "除权除息日": "ex_date"})
    div["dps"] = pd.to_numeric(div["dps10"], errors="coerce") / 10.0
    div["ex_date"] = pd.to_datetime(div["ex_date"], errors="coerce")
    div = div.dropna(subset=["ex_date", "dps"])
    div = div[div["dps"] > 0].drop_duplicates(subset=["代码", "ex_date"], keep="last")
    div.to_parquet(fundamental_path("dividends"), index=False)
    print(f"[分红] 重建 {len(div)} 个除息事件，最新除息日 {div['ex_date'].max().date()}", flush=True)
    return div