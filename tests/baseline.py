"""行为指纹捕获：重构前后必须逐位一致。

用途：为「实现重构、行为不变」提供可复现证据。捕获内容覆盖四条主链路——
实盘筛选（快照/asof 双模式）、研究面板与选权、监测、模拟盘状态，以及纯口径函数。

确定性保证（避免基线随网络/日期漂移）：
- 行情快照固定用 tests/fixtures/spot_20261218.parquet
- 财报绕过 7 天新鲜度直接读盘（口径不变，只是不重新联网）
- asof 固定为 2026-12-31（仓库最新交易日）
- 面板/组合状态读本地文件，不触发任何重建

用法：
  python tests/baseline.py --write     # 捕获并写入 tests/fixtures/behavior_baseline.json
  python tests/baseline.py             # 捕获并与基线对比（退出码 0=一致）
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIX = ROOT / "tests" / "fixtures"
BASELINE = FIX / "behavior_baseline.json"
# 财报快照：get_yjbb 有 7 天新鲜度，过期会联网重拉并改写生产仓库（regression_lm 已实测触发）。
# 快照放本地 gitignore 缓存而非 fixtures（35 个文件 29MB，不宜入库）；基线 JSON 记录其哈希。
SNAP = ROOT / "data" / "baseline_snapshot"   # 与 paths.default().data 一致
ASOF = "2026-12-31"
# (pool, rule, 组合级 top_n 覆盖) —— 与 config/portfolios.yaml 生效组合一致
PORTFOLIOS = [("lm300500", "lm_liq_v1", 5), ("sc_liq", "sc_lowturn_v1", 5)]
PANEL_SLICE_START = "2023-01-01"   # 研究链路指纹只取近 4 年，兼顾代表性与耗时


def _frozen_spot():
    return pd.read_parquet(FIX / "spot_20261218.parquet"), {
        "source": "frozen_fixture", "fetched_at": "fixture"}


def ensure_snapshot():
    """把会被测试隐式改写的财报文件复制到本地快照（幂等，已存在则跳过）。"""
    src = ROOT / "data" / "fundamentals"
    SNAP.mkdir(parents=True, exist_ok=True)
    copied = 0
    for p in sorted(src.glob("yjbb_*.parquet")) + [src / "dividends.parquet"]:
        if p.exists() and not (SNAP / p.name).exists():
            (SNAP / p.name).write_bytes(p.read_bytes())
            copied += 1
    return copied


def _install_deterministic_io(heal=False):
    """把会触网的入口换成确定性实现；不改变任何业务口径。

    heal=True 时补齐缺失的快照文件——**仅在 --write 重新冻结基线时允许**。
    对比时必须 heal=False：否则缺失的快照会被悄悄从仓库补回，输入漂移永远检测不到
    （2027-01-01 实测：自动补齐掩盖了快照缺失，漂移检测形同虚设）。
    """
    from core import data as D
    D.get_spot = lambda *a, **k: _frozen_spot()
    if heal:
        ensure_snapshot()

    _orig_fp = D.fundamental_path

    def _fp(name):
        if name == "":            # quarter_ends() 用 fundamental_path("").parent 做 glob
            return SNAP / ".parquet"
        p = SNAP / f"{name}.parquet"
        return p if p.exists() else _orig_fp(name)
    D.fundamental_path = _fp


def _paths():
    from core.config import paths as _p
    return _p.current()


def fp_inputs():
    """输入指纹：用于区分「重构改坏行为」与「输入数据变了」。

    基线只对同一份输入有意义。输入漂移时必须显式报告并要求重新确认，
    而不是把它误判成重构回归。
    """
    import hashlib
    from core import data as D

    def _sha(p):
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:16]

    out = {}
    # 财报快照（本地 gitignore 缓存；缺失/变动都会在此暴露）
    out["fundamentals_snapshot"] = {p.name: _sha(p) for p in sorted(SNAP.glob("*.parquet"))}
    # 面板（内容哈希，重建即漂移）
    out["panels"] = {pool: _sha(D.panel_path(pool))
                     for pool, _r, _n in PORTFOLIOS if D.panel_path(pool).exists()}
    # 指数成分与上市日期（90/30 天缓存）
    for name in ("constituents_000300", "constituents_000905"):
        p = D.index_path(name)
        if p.exists():
            out.setdefault("index", {})[name] = _sha(p)
    ld = _paths().data / "universe" / "listing_dates.parquet"
    if ld.exists():
        out["listing_dates"] = _sha(ld)
    # 行情仓库：内容哈希过重，用规模摘要（更新会改 mtime/字节数，足以检出漂移）
    mkt = _paths().data / "market"
    n, total, newest = 0, 0, 0.0
    for p in mkt.glob("*/*.parquet"):
        st = p.stat()
        n += 1
        total += st.st_size
        newest = max(newest, st.st_mtime)
    out["market"] = {"files": n, "total_bytes": total, "newest_mtime": round(newest, 0)}
    # 组合状态
    from core import paper as P
    from core.schema import load_portfolios
    out["portfolios"] = {}
    for pdef in load_portfolios():
        sp = P.state_path(pdef.id)
        out["portfolios"][pdef.id] = _sha(sp) if sp.exists() else None
    return out


def _col_hashes(df, cols=None):
    """逐列哈希（比整表哈希更可诊断：能定位到哪一列变了）。"""
    out = {}
    for c in (cols or df.columns):
        if c not in df.columns:
            out[c] = "MISSING"
            continue
        out[c] = int(pd.util.hash_pandas_object(df[c], index=False).sum())
    return out


def _r(x, nd=8):
    """浮点规整，避免 -0.0 / 末位噪声导致假不一致。"""
    if x is None:
        return None
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return round(float(x), nd)


def fp_screen():
    from pipelines.screen import screen
    out = {}
    for pool, rule, top_n in PORTFOLIOS:
        for mode, asof in (("asof", ASOF), ("snapshot", None)):
            r = screen(pool, rule, write=False, top_n=top_n, asof_date=asof)
            top = r["top"]
            uni = r["universe"]
            out[f"{pool}/{rule}/{mode}"] = {
                "targets": {k: _r(v) for k, v in sorted(r["targets"].items())},
                "top_n": len(top),
                "top_codes": sorted(top["代码"].astype(str).tolist()),
                "top_fields": {c: [_r(v) for v in top[c].tolist()]
                               for c in ("price", "pe", "pb", "score") if c in top.columns},
                "universe_shape": list(uni.shape),
                "universe_codes_hash": int(pd.util.hash_pandas_object(
                    pd.Series(sorted(uni["代码"].astype(str))), index=False).sum()),
                "meta_report_q": r["meta"]["report_q"],
                "meta_asof": r["meta"].get("asof"),
            }
    return out


def fp_panel():
    from core import data as D
    out = {}
    for pool, _rule, _n in PORTFOLIOS:
        p = D.panel_path(pool)
        if not p.exists():
            out[pool] = "NO_PANEL"
            continue
        df = pd.read_parquet(p)
        out[pool] = {
            "shape": list(df.shape),
            "n_codes": int(df["code"].nunique()),
            "date_min": str(pd.to_datetime(df["date"]).min().date()),
            "date_max": str(pd.to_datetime(df["date"]).max().date()),
            "columns": list(df.columns),
            "col_hashes": _col_hashes(df),
        }
    return out


def fp_build_panel():
    """build_panel 指纹：小样本重建到临时路径（不覆盖真实面板）。

    面板构建原先不在闸门覆盖内，而 Phase 2 要改它用到的流通市值代理公式——
    必须先补覆盖再动公式，否则改坏了查不出来。
    """
    import tempfile

    from core import data as D
    from core.pipeline import build_panel

    out = {}
    _orig = D.panel_path
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        D.panel_path = lambda pool_id: tmp / f"{pool_id}.parquet"
        try:
            for pool, _rule, _n in PORTFOLIOS:
                uni = pd.read_parquet(D.universe_path(pool))
                codes = sorted(uni["code"].astype(str))[:12]
                codes = [c for c in codes
                         if D.market_path(c, "raw").exists() and D.market_path(c, "hfq").exists()]
                panel = build_panel(pool, codes, start="2024-01-31", end="2026-12-31")
                out[pool] = {
                    "codes": codes,
                    "shape": list(panel.shape),
                    "columns": list(panel.columns),
                    "col_hashes": _col_hashes(panel),
                    "size_notna": int(panel["size"].notna().sum()),
                }
        finally:
            D.panel_path = _orig
    return out


def fp_research():
    """研究链路：面板切片上的因子 IC 与 WF 选权。"""
    from core import data as D
    from core.pipeline import factor_ic, train_weights
    from core.schema import load_rule
    out = {}
    for pool, rule_id, _n in PORTFOLIOS:
        p = D.panel_path(pool)
        if not p.exists():
            continue
        panel = pd.read_parquet(p)
        panel["date"] = pd.to_datetime(panel["date"])
        panel = panel[panel["date"] >= pd.Timestamp(PANEL_SLICE_START)]
        rule = load_rule(rule_id)
        ics = {}
        for f in rule.factors:
            if f not in panel.columns:
                ics[f] = "MISSING"
                continue
            st, _ = factor_ic(panel, f, f in rule.lower_better, quarterly_only=True)
            ics[f] = {k: _r(v) for k, v in st.items()}
        cands = {f: (f in rule.lower_better) for f in rule.factors if f in panel.columns}
        w, stats = train_weights(panel, cands, pd.Timestamp("2026-01-01"))
        out[pool] = {
            "slice_rows": len(panel),
            "factor_ic": ics,
            "train_weights": ({k: _r(v) for k, v in sorted(w.items())} if w else None),
            "train_stats_keys": sorted(stats),
        }
    return out


def fp_monitor():
    from core import monitor as M
    from core.schema import load_rule
    out = {}
    for pool, rule_id, _n in PORTFOLIOS:
        rule = load_rule(rule_id)
        factors = {f: (f in rule.lower_better) for f in rule.factors}
        out[pool] = M.rolling_ic(pool, factors, rule=rule)
    return out


def fp_portfolio():
    from core import paper as P
    from core.schema import load_portfolios
    out = {}
    for pdef in load_portfolios():
        st = P.load_state(pdef.id)
        if st is None:
            out[pdef.id] = "NO_STATE"
            continue
        out[pdef.id] = {
            "cash": _r(st.get("cash")),
            "holdings": {k: int(v) for k, v in sorted((st.get("holdings") or {}).items())},
            "last_rebalance": st.get("last_rebalance"),
            "nav_len": len(st.get("nav") or []),
            "trades_len": len(st.get("trades") or []),
            "holdings_since": {k: str(v) for k, v in sorted((st.get("holdings_since") or {}).items())},
            "dividends_marked_through": st.get("dividends_marked_through"),
        }
    return out


def fp_pure():
    """纯口径函数：这些是 Phase 2 收敛的对象，必须先锁住现有行为。"""
    import numpy as np
    from core.factors import apply_rule_score, composite, neutral_rank
    from core.domain.filters import apply_filters
    from core.pipeline import avail_date, latest_report_date, limit_up_closed
    from core.schema import load_rule

    out = {}
    # PIT 披露日与最新报告期
    out["avail_date"] = {q: str(avail_date(q).date())
                         for q in ("20190331", "20190630", "20190930", "20191231", "20260630")}
    out["latest_report_date"] = {d: latest_report_date(pd.Timestamp(d).date())
                                 for d in ("2026-12-31", "2027-01-01", "2026-05-01", "2026-08-31")}

    # 涨停（回测口径）：合成序列同时覆盖真阳性与真阴性，并锁定创业板
    # 2020-08-24 前 10% / 后 20% 的生效日分支——这正是与模拟盘实现的分歧点。
    # 注：limit_up_codes 读磁盘行情，会随数据更新漂移，不进基线（已由 tests/test_core.py 覆盖）。
    def _series(pairs):
        return pd.Series([p for _, p in pairs],
                         index=pd.to_datetime([d for d, _ in pairs]))

    flat = _series([("2026-12-29", 10.0), ("2026-12-30", 10.0), ("2026-12-31", 11.0)])
    old = _series([("2020-01-02", 10.0), ("2020-01-03", 11.0)])
    up20 = _series([("2026-12-29", 10.0), ("2026-12-30", 10.0), ("2026-12-31", 12.0)])
    cases = {
        "主板+10%@2026": ("600000", "2026-12-31", flat),      # 涨停
        "主板+10%@2020": ("600000", "2020-01-03", old),       # 涨停
        "创业板+10%@2026": ("300750", "2026-12-31", flat),    # 非涨停（20%板）
        "创业板+10%@2020": ("300750", "2020-01-03", old),     # 涨停（当时10%板）
        "创业板+20%@2026": ("300750", "2026-12-31", up20),    # 涨停
        "科创板+10%@2026": ("688001", "2026-12-31", flat),    # 非涨停（20%板）
        "科创板+20%@2026": ("688001", "2026-12-31", up20),    # 涨停
        "无前收@2026": ("600000", "2026-12-28", flat),        # 边界：i<1
    }
    out["limit_up_closed"] = {
        name: limit_up_closed(code, pd.Timestamp(d), {code: s})
        for name, (code, d, s) in cases.items()
    }

    # 筛选口径
    df = pd.DataFrame({
        "name": ["甲", "ST乙", "丙", "丁", "戊"],
        "price": [10.0, 5.0, 2.5, 8.0, np.nan],
        "amount": [6e7, 6e7, 2e7, 6e7, 6e7],
        "market_cap": [5e9, 5e9, 5e9, 1e9, 5e9],
        "pe_ttm": [20.0, 20.0, 20.0, 20.0, 20.0],
        "pb": [2.0, 2.0, 2.0, 2.0, 2.0],
        "eps_ttm": [0.5, 0.5, 0.5, 0.5, 0.5],
        "industry": ["银行", "电子", "电子", "医药", "电子"],
    })
    rule = load_rule("sc_lowturn_v1")
    out["apply_filters"] = {
        "rows": int(len(apply_filters(df.copy(), rule.filters, rule.factors))),
        "codes": sorted(apply_filters(df.copy(), rule.filters, rule.factors)["name"].tolist()),
    }

    # 中性化与打分
    cs = pd.DataFrame({
        "industry": ["电子"] * 4 + ["医药"] * 4,
        "f1": [1.0, 2, 3, 4, 5, 6, 7, 8],
        "f2": [8.0, 7, 6, 5, 4, 3, 2, 1],
        "size": [1e9, 2e9, 3e9, 4e9, 5e9, 6e9, 7e9, 8e9],
    })
    out["neutral_rank"] = {m: [_r(v) for v in neutral_rank(cs, "f1", m).tolist()]
                           for m in ("plain", "shrink", "none")}
    out["composite"] = {k: [_r(v) for v in composite(cs, {"f1": 0.5, "f2": 0.5}, ["f2"],
                                                      "none", "plain", sq).tolist()]
                        for k, sq in (("size_neutral", True), ("plain_only", False))}
    r2 = load_rule("lm_liq_v1")
    cs2 = cs.assign(amihud_20d=[1.0, 2, 3, 4, 5, 6, 7, 8], amount_20d=[8.0, 7, 6, 5, 4, 3, 2, 1])
    out["apply_rule_score"] = [_r(v) for v in apply_rule_score(cs2, r2)["score"].tolist()]
    return out


def capture(heal=False):
    _install_deterministic_io(heal=heal)
    return {
        "asof": ASOF,
        "panel_slice_start": PANEL_SLICE_START,
        "inputs": fp_inputs(),
        "screen": fp_screen(),
        "panel": fp_panel(),
        "build_panel": fp_build_panel(),
        "research": fp_research(),
        "monitor": fp_monitor(),
        "portfolio": fp_portfolio(),
        "pure": fp_pure(),
    }


def diff(a, b, path=""):
    """返回差异路径列表（空=完全一致）。"""
    out = []
    if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return [f"{path}: 类型 {type(a).__name__} != {type(b).__name__}"]
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: 基线缺失")
            elif k not in b:
                out.append(f"{path}.{k}: 当前缺失")
            else:
                out += diff(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: 长度 {len(a)} != {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                out += diff(x, y, f"{path}[{i}]")
    elif a != b:
        out.append(f"{path}: {a!r} != {b!r}")
    return out


def main():
    writing = "--write" in sys.argv
    cur = capture(heal=writing)
    if writing:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(json.dumps(cur, ensure_ascii=False, indent=2, sort_keys=True),
                            encoding="utf-8")
        print(f"[基线] 已写入 {BASELINE}")
        return 0
    if not BASELINE.exists():
        print(f"[基线] 缺少 {BASELINE}，先运行 --write")
        return 2
    base = json.loads(BASELINE.read_text(encoding="utf-8"))

    # 先判输入：输入变了就不是重构问题，必须显式重新确认基线
    drift = diff(base.get("inputs", {}), cur.get("inputs", {}), "inputs")
    if drift:
        print(f"[基线] 输入漂移 {len(drift)} 处 —— 基线不可比，不能据此判断行为是否改变：")
        for line in drift[:30]:
            print("  -", line)
        print("[基线] 确认新输入下的行为正确后，运行 --write 重新冻结基线")
        return 3

    d = diff({k: v for k, v in base.items() if k != "inputs"},
             {k: v for k, v in cur.items() if k != "inputs"})
    if not d:
        print("[基线] 输入一致，行为一致 ✔")
        return 0
    print(f"[基线] 输入一致，但发现 {len(d)} 处行为差异：")
    for line in d[:60]:
        print("  -", line)
    if len(d) > 60:
        print(f"  ... 另有 {len(d) - 60} 处")
    return 1


if __name__ == "__main__":
    sys.exit(main())
