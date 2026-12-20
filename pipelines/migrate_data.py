"""M1 数据迁移：旧目录 → 统一仓库（复制，旧路径保留至M2回归通过）。幂等。"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD_R = ROOT / "research" / "data"
NEW = ROOT / "data"


def cp(src, dst):
    if not src.exists() or dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def main():
    n = 0
    for kind, old_dir in [("raw", "hist_raw"), ("hfq", "hist_hfq_full"), ("hfq_tax", "hist_hfq_tax")]:
        for p in (OLD_R / old_dir).glob("*.parquet"):
            n += cp(p, NEW / "market" / p.stem / f"{kind}.parquet")
    for pat in ["yjbb_*.parquet", "fhps_*.parquet", "dividends.parquet"]:
        for p in OLD_R.glob(pat):
            n += cp(p, NEW / "fundamentals" / p.name)
    for p in OLD_R.glob("index_*.parquet"):
        n += cp(p, NEW / "index" / p.name.replace("index_", ""))
    n += cp(OLD_R / "constituents.parquet", NEW / "universe" / "lm300500" / "2026-12-20.parquet")
    n += cp(OLD_R / "panel.parquet", NEW / "panels" / "lm300500" / "panel.parquet")
    for p in (ROOT / "screener" / "cache").glob("spot*"):
        n += cp(p, NEW / "spot" / p.name)
    print(f"[迁移] 复制 {n} 个文件到统一仓库（旧目录保留）")


if __name__ == "__main__":
    main()