"""数据更新调度：增量续尾、并发与自适应调速、指数续尾、分红事件重建。

职责边界：只做「把仓库更新到目标交易日」的编排；取数与写盘分别委托
`sources`（外部源）与 `store`（仓库布局）。

跨模块调用一律走模块属性（store.xxx / sources.yyy），
以保证测试补丁对全包生效。
"""
import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

from core.config import paths
from core.data import sources, store


def incremental_fetch(codes, kinds=("raw", "hfq"), log=None, workers=1):
    """只拉仓库缺失的 (code, kind)，断点续传。workers>1 时分块并发+自适应调速。"""
    todo = [(c, k) for c in codes for k in kinds if not store.market_path(c, k).exists()]
    print(f"[增量拉取] 需求 {len(codes)*len(kinds)}，已有 {len(codes)*len(kinds)-len(todo)}，"
          f"待拉 {len(todo)}，并发 {workers}", flush=True)
    failed = []
    if workers <= 1:
        for i, (c, k) in enumerate(todo):
            try:
                sources.fetch_hist(c, k)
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
                futs = {ex.submit(sources.fetch_hist, c, k): (c, k) for c, k in chunk}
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
                Path(log).write_text(json.dumps({"done": done, "total": len(todo),
                                                 "failed": failed[-50:]}, ensure_ascii=False))
    if log:
        Path(log).write_text(json.dumps({"done": len(todo), "total": len(todo),
                                         "failed": failed}, ensure_ascii=False))
    print(f"[增量拉取] 完成，失败 {len(failed)}", flush=True)
    return failed


def update_hist(code, kind, target_date, overlap_days=10):
    """增量续尾到 target_date。

    安全机制：取回重叠窗口（last-overlap ~ target），与本地重叠日收盘价比对；
    偏差 > 0.01%（复权基准漂移/数据修订）或无重叠（长期停牌）→ 全量重拉。
    返回状态：fresh / updated / refetched / fetched_full / no_new。
    """
    p = store.market_path(code, kind)
    target = pd.Timestamp(target_date)
    if not p.exists():
        sources.fetch_hist(code, kind, end=target.strftime("%Y%m%d"))
        return "fetched_full"
    dc = "日期" if kind == "raw" else "date"
    cc = "收盘" if kind == "raw" else "close"
    old = pd.read_parquet(p)
    old[dc] = pd.to_datetime(old[dc])
    last = old[dc].max()
    if last >= target:
        return "fresh"
    start = (last - pd.Timedelta(days=overlap_days)).strftime("%Y%m%d")
    new = sources._fetch_hist_range(code, kind, start, target.strftime("%Y%m%d"))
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
        full = sources._fetch_hist_range(code, kind, "20180101", target.strftime("%Y%m%d"))
        full[dc] = pd.to_datetime(full[dc])
        full = full.drop_duplicates(subset=dc, keep="last").sort_values(dc)
        full.to_parquet(p, index=False)
        return "refetched"
    merged = pd.concat([old, new[new[dc] > last]], ignore_index=True)
    merged = merged.drop_duplicates(subset=dc, keep="last").sort_values(dc)
    # schema 归一（2027-01-01 审计）：旧文件可能带历史遗留的多余列（如 hfq 的
    # turnover/amount），与 _fetch_hist_range 的规范列 concat 会取并集并填 NaN，
    # 使这些列在新增行上静默全为 NaN。以 new 的列集（规范集）为准写盘。
    merged = merged[list(new.columns)]
    merged.to_parquet(p, index=False)
    return "updated"


def update_market(codes, kinds=("raw", "hfq"), target_date=None, workers=5, log=None):
    """并发增量更新。返回 (状态统计, 各kind变更代码, 失败清单)。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    if target_date is None:
        idx = pd.read_parquet(store.index_path("000300"))
        col = "日期" if "日期" in idx.columns else "date"
        target_date = pd.to_datetime(idx[col]).max()
    target_date = pd.Timestamp(target_date)
    todo = []
    for c in codes:
        for k in kinds:
            last = store.last_local_date(c, k)
            if last is None or last < target_date:
                todo.append((c, k))
    print(f"[更新] 目标交易日 {target_date.date()}，需求 {len(codes)*len(kinds)}，"
          f"待更新 {len(todo)}，并发 {workers}", flush=True)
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
    p = store.index_path(code)
    if not p.exists():
        return sources.get_index(code)
    old = pd.read_parquet(p)
    col = "日期" if "日期" in old.columns else "date"
    old[col] = pd.to_datetime(old[col])
    last = old[col].max()
    end = datetime.now().strftime("%Y%m%d")
    if code.upper().startswith("H") or code in ("932000", "000852"):
        new = sources.fetch_index_csindex(code, (last - pd.Timedelta(days=7)).strftime("%Y%m%d"), end)
        new[col] = pd.to_datetime(new[col])
        merged = pd.concat([old, new[new[col] > last]], ignore_index=True)
        merged = merged.drop_duplicates(subset=col, keep="last").sort_values(col)
    else:
        merged = sources.fetch_index_sina(code)
        merged[col] = pd.to_datetime(merged[col])
    merged.to_parquet(p, index=False)
    return merged


def rebuild_dividends(refresh=()):
    """重拉指定财报期分红方案（refresh），汇总全部 fhps 重建 dividends.parquet。

    注：刷新路径现统一走 sources.fetch_fhps_raw（含字段断言），
    与 data-warehouse 规格「分红方案 MUST 通过字段断言」对齐——
    原实现此路径直接 fetch_retry 落盘、缺断言，属收紧而非放宽。
    """
    for q in refresh:
        df = sources.fetch_fhps_raw(q)
        df.to_parquet(store.fundamental_path(f"fhps_{q}"), index=False)
        time.sleep(1.0)
    frames = [pd.read_parquet(p)
              for p in sorted((paths.current().data / "fundamentals").glob("fhps_*.parquet"))]
    all_df = pd.concat(frames, ignore_index=True)
    all_df["代码"] = all_df["代码"].astype(str)
    div = all_df[["代码", "名称", "现金分红-现金分红比例", "除权除息日", "方案进度", "股权登记日"]].copy()
    div = div.rename(columns={"现金分红-现金分红比例": "dps10", "除权除息日": "ex_date"})
    div["dps"] = pd.to_numeric(div["dps10"], errors="coerce") / 10.0
    div["ex_date"] = pd.to_datetime(div["ex_date"], errors="coerce")
    div = div.dropna(subset=["ex_date", "dps"])
    div = div[div["dps"] > 0].drop_duplicates(subset=["代码", "ex_date"], keep="last")
    div.to_parquet(store.fundamental_path("dividends"), index=False)
    print(f"[分红] 重建 {len(div)} 个除息事件，最新除息日 {div['ex_date'].max().date()}", flush=True)
    return div
