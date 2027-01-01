"""增量数据拉取 CLI：--pool X [--kinds raw,hfq] [--tax]。"""
import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import paths  # noqa: E402
from core import data as D  # noqa: E402
from core.universe import resolve  # noqa: E402
from pipelines.build_tax_bars import build_tax_bars  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True)
    ap.add_argument("--kinds", default="raw,hfq")
    ap.add_argument("--tax", action="store_true")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--sample", type=int, default=None, help="分层抽样试点（按板块比例，seed=42）")
    args = ap.parse_args()
    df = resolve(args.pool)
    if args.sample:
        parts = []
        for board, g in df.groupby(df["code"].str[:2]):
            n = max(1, round(args.sample * len(g) / len(df)))
            parts.append(g.sample(n=min(n, len(g)), random_state=42))
        df = pd.concat(parts)
        print(f"[试点] 分层抽样 {len(df)} 只（seed=42）", flush=True)
    codes = df["code"].tolist()
    failed = D.incremental_fetch(codes, tuple(args.kinds.split(",")),
                                 log=paths.current().reports / f"fetch_{args.pool}{'_pilot' if args.sample else ''}.json",
                                 workers=args.workers)
    if args.tax:
        build_tax_bars(codes)
    print(f"[fetch:{args.pool}] 完成，失败 {len(failed)}", flush=True)


if __name__ == "__main__":
    main()