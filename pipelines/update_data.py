"""数据更新 CLI：检查本地新鲜度 + 增量续尾到最新交易日。

用法：
  python pipelines/update_data.py --check-only          # 只检查，不下载
  python pipelines/update_data.py --workers 5           # 全仓库更新（推荐）
  python pipelines/update_data.py --pool sc_liq         # 只更新指定池的代码

流程：指数续尾(定最新交易日) → 快照刷新 → 分红方案刷新重建 →
新鲜度检查 → 日线增量续尾(重叠校验防复权漂移) → 税务行情重建(仅变更) →
池快照存档 → 汇总报告 reports/update_YYYYMMDD.json
"""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import paths  # noqa: E402
from core import data as D  # noqa: E402
from core.pipeline import latest_report_date  # noqa: E402
from core.schema import load_portfolios  # noqa: E402
from pipelines.build_tax_bars import build_tax_bars  # noqa: E402
from core.universe import resolve  # noqa: E402

INDICES = ["000300", "H00300", "932000"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=None, help="限定池子代码；缺省=仓库全部代码")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--skip-dividends", action="store_true")
    args = ap.parse_args()

    # --check-only：严格只读——不联网、不写文件，仅用本地指数日期与本地清单检查新鲜度
    if args.check_only:
        idx = pd.read_parquet(D.index_path("000300"))
        col = "日期" if "日期" in idx.columns else "date"
        target = pd.to_datetime(idx[col]).max()
        print(f"[目标] 最新交易日 {target.date()}（本地指数，不联网）", flush=True)
        if args.pool:
            up = D.universe_path(args.pool)
            codes = pd.read_parquet(up)["code"].astype(str).tolist() if up is not None else []
        else:
            codes = sorted(p.name for p in (paths.current().data / "market").iterdir() if p.is_dir())
        rep = D.check_freshness(codes, kinds=("raw", "hfq", "hfq_tax"), target_date=target)
        for k, v in rep.items():
            print(f"[检查] {k}: 落后 {v['stale_count']}/{len(codes)}，最新日期分布 {v['top_last_dates']}", flush=True)
        print("[check-only] 检查完毕（只读，未联网、未写入）", flush=True)
        return

    # 1. 指数续尾 → 最新交易日；同时刷新前瞻交易日历（窗口判定用）
    try:
        cal = D.update_trade_calendar()
        if cal is not None:
            print(f"[日历] 交易日历缓存至 {pd.to_datetime(cal['date']).max().date()}（{len(cal)} 行）", flush=True)
    except Exception as e:
        print(f"[日历] 交易日历刷新失败: {type(e).__name__} {str(e)[:100]}", flush=True)
    for ic in INDICES:
        try:
            df = D.update_index(ic)
            col = "日期" if "日期" in df.columns else "date"
            print(f"[指数] {ic} -> {pd.to_datetime(df[col]).max().date()}（{len(df)} 行）", flush=True)
        except Exception as e:
            print(f"[指数] {ic} 更新失败: {type(e).__name__} {str(e)[:100]}", flush=True)
    idx = pd.read_parquet(D.index_path("000300"))
    col = "日期" if "日期" in idx.columns else "date"
    target = pd.to_datetime(idx[col]).max()
    print(f"[目标] 最新交易日 {target.date()}", flush=True)

    # 2. 快照（12h 缓存自动刷新）
    spot, meta = D.get_spot()
    print(f"[快照] {len(spot)} 只，{meta['fetched_at']}，{meta['source']}", flush=True)

    # 3. 分红方案刷新（最新财报期）+ 重建除息事件库
    if not args.skip_dividends:
        D.rebuild_dividends(refresh=[latest_report_date()])

    # 4. 代码范围 + 新鲜度检查
    if args.pool:
        codes = resolve(args.pool, save=False)["code"].tolist()
    else:
        codes = sorted(p.name for p in (paths.current().data / "market").iterdir() if p.is_dir())
    rep = D.check_freshness(codes, kinds=("raw", "hfq", "hfq_tax"), target_date=target)
    for k, v in rep.items():
        print(f"[检查] {k}: 落后 {v['stale_count']}/{len(codes)}，最新日期分布 {v['top_last_dates']}", flush=True)

    # 5. 日线增量续尾
    log = paths.current().reports / f"update_{date.today().strftime('%Y%m%d')}.json"
    stats, changed, failed = D.update_market(codes, target_date=target,
                                             workers=args.workers, log=log)

    # 6. 税务行情重建：本轮 hfq 变更的 + hfq_tax 落后于 hfq 的（如上次中断/单独更新留下的陈旧税行情）
    stale_tax = []
    for c in codes:
        hp, tp = D.market_path(c, "hfq"), D.market_path(c, "hfq_tax")
        if not hp.exists():
            continue
        if not tp.exists() or D.last_local_date(c, "hfq_tax") < D.last_local_date(c, "hfq"):
            stale_tax.append(c)
    rebuild = sorted(set(changed["hfq"]) | set(stale_tax))
    if rebuild:
        build_tax_bars(rebuild, force=True)
        if stale_tax:
            print(f"[税务行情] 其中 {len(stale_tax)} 只为陈旧补建（hfq_tax 落后于 hfq）", flush=True)

    # 7. 活跃池快照存档（向前积累，缓解幸存者偏差）
    for pool in sorted({p.pool for p in load_portfolios()}):
        try:
            resolve(pool)
        except Exception as e:
            print(f"[池快照] {pool} 失败: {e}", flush=True)

    # 8. 汇总
    summary = {"updated_at": datetime.now().isoformat(timespec="seconds"),
               "target_trading_day": str(target.date()), "codes": len(codes),
               "stats": stats, "changed": {k: len(v) for k, v in changed.items()},
               "failed": failed}
    log.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[完成] {stats}，hfq 变更 {len(changed['hfq'])} 只已重建税务行情，失败 {len(failed)}", flush=True)
    if failed:
        print("[提示] 重跑本命令可断点续传补缺", flush=True)


if __name__ == "__main__":
    main()