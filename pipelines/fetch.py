"""增量数据拉取 CLI：--pool X [--kinds raw,hfq] [--tax]。"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import data as D  # noqa: E402
from pipelines.universe import resolve  # noqa: E402
from pipelines.build_tax_bars import build_tax_bars  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", required=True)
    ap.add_argument("--kinds", default="raw,hfq")
    ap.add_argument("--tax", action="store_true")
    args = ap.parse_args()
    codes = resolve(args.pool)["code"].tolist()
    failed = D.incremental_fetch(codes, tuple(args.kinds.split(",")),
                                 log=ROOT / "reports" / f"fetch_{args.pool}.json")
    if args.tax:
        build_tax_bars(codes)
    print(f"[fetch:{args.pool}] 完成，失败 {len(failed)}", flush=True)


if __name__ == "__main__":
    main()