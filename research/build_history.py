"""阶段1：历史数据底座构建。

股票池：沪深300 + 中证500 当前成分股（约800只）
数据：
  1. 季度业绩报表 2018Q1-2026Q3（含上年同期，供 TTM 计算）
  2. 成分股日线 2018-01 至今（不复权 -> 估值；后复权 -> 收益率）
  3. 月度因子面板 panel.parquet（PIT 对齐 + 前向收益）

PIT 规则（保守）：财报按法定披露截止日视为可用——
  一季报/年报 -> 当年5月1日；中报 -> 9月1日；三季报 -> 11月1日。
  不用"最新公告日期"列（含后期更正公告，会引入前视偏差）。

运行：
  python build_history.py --limit 8     # 小样本测试
  python build_history.py               # 全量（断点续传，缓存命中自动跳过）
  python build_history.py --panel-only  # 只重建面板
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import akshare as ak
import pandas as pd
from akshare.utils.http import Push2RateLimitError

DATA = Path(__file__).resolve().parent / "data"
HIST_START = "20180101"
HIST_END = datetime.now().strftime("%Y%m%d")
THROTTLE = 0.35

REV_G = "营业总收入-同比增长"
PROFIT_G = "净利润-同比增长"


def quarter_ends():
    out = []
    for y in range(2018, 2027):
        for m, d in [(3, 31), (6, 30), (9, 30), (12, 31)]:
            if (y, m) > (2026, 9):
                return out
            out.append(f"{y}{m:02d}{d}")
    return out


def avail_date(q):
    y, m = int(q[:4]), int(q[4:6])
    if m == 3:
        return pd.Timestamp(y, 5, 1)
    if m == 6:
        return pd.Timestamp(y, 9, 1)
    if m == 9:
        return pd.Timestamp(y, 11, 1)
    return pd.Timestamp(y + 1, 5, 1)


AVAIL = {q: avail_date(q) for q in quarter_ends()}


def fetch_retry(fn, *args, tries=3, **kwargs):
    for i in range(tries):
        try:
            return fn(*args, **kwargs)
        except Push2RateLimitError:
            print(f"[限流] 等待 300s 后重试 ({i+1}/{tries})", flush=True)
            time.sleep(300)
        except Exception as e:
            print(f"[重试 {i+1}/{tries}] {type(e).__name__}: {e}", flush=True)
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"请求失败（已重试 {tries} 次）: {fn.__name__} {args}")


def get_constituents():
    p = DATA / "constituents.parquet"
    if p.exists() and time.time() - p.stat().st_mtime < 90 * 86400:
        return pd.read_parquet(p)
    c300 = fetch_retry(ak.index_stock_cons_csindex, symbol="000300")
    c500 = fetch_retry(ak.index_stock_cons_csindex, symbol="000905")
    df = pd.concat([
        c300[["成分券代码", "成分券名称"]].assign(index="000300"),
        c500[["成分券代码", "成分券名称"]].assign(index="000905"),
    ]).rename(columns={"成分券代码": "code", "成分券名称": "name"})
    df["code"] = df["code"].astype(str)
    df = df.drop_duplicates(subset="code", ignore_index=True)
    DATA.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    print(f"[成分股] 沪深300+中证500 合计 {len(df)} 只（当前成分，存在幸存者偏差，报告需注明）", flush=True)
    return df


def get_yjbb(q):
    p = DATA / f"yjbb_{q}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    df = fetch_retry(ak.stock_yjbb_em, date=q)
    df.to_parquet(p, index=False)
    time.sleep(1.0)
    return df


def _tx_symbol(code):
    return ("sh" if code.startswith(("60", "68")) else "sz") + code


def get_hist(code, adjust):
    """日线历史：首选腾讯（东财 push2his 易限流），失败回退东财。

    统一归一化为 日期/收盘/换手率 列后缓存。
    """
    sub = "hist_raw" if adjust == "" else "hist_hfq"
    p = DATA / sub / f"{code}.parquet"
    if p.exists():
        return pd.read_parquet(p)
    try:
        df = fetch_retry(
            ak.stock_zh_a_hist_tx, symbol=_tx_symbol(code),
            start_date=HIST_START, end_date=HIST_END, adjust=adjust,
        )
        df = df.rename(columns={"date": "日期", "close": "收盘", "turnover": "换手率"})
        df["日期"] = pd.to_datetime(df["日期"])
        df["换手率"] = pd.to_numeric(df["换手率"], errors="coerce") * 100
        df = df[["日期", "收盘", "换手率"]]
    except Exception as e:
        print(f"[回退东财] {code}: {type(e).__name__}", flush=True)
        df = fetch_retry(
            ak.stock_zh_a_hist_em, symbol=code, period="daily",
            start_date=HIST_START, end_date=HIST_END, adjust=adjust,
        )
        df["日期"] = pd.to_datetime(df["日期"])
        df = df[["日期", "收盘", "换手率"]]
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    time.sleep(THROTTLE)
    return df


def collect(limit=None):
    cons = get_constituents()
    codes = cons["code"].tolist()
    if limit:
        codes = codes[:limit]

    quarters = quarter_ends()
    for i, q in enumerate(quarters):
        df = get_yjbb(q)
        print(f"[财报 {i+1}/{len(quarters)}] {q}: {len(df)} 行", flush=True)

    failed = []
    for i, code in enumerate(codes):
        try:
            get_hist(code, "")
            get_hist(code, "hfq")
        except Exception as e:
            failed.append(code)
            print(f"[失败] {code}: {e}", flush=True)
        if (i + 1) % 50 == 0:
            print(f"[日线进度] {i+1}/{len(codes)}，失败 {len(failed)}", flush=True)
    if failed:
        (DATA / "failed_codes.json").write_text(json.dumps(failed))
        print(f"[日线] 完成，失败 {len(failed)} 只已记录 failed_codes.json", flush=True)
    else:
        print(f"[日线] 全部 {len(codes)} 只完成", flush=True)
    return cons, codes


def _num(x):
    if x is None:
        return None
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return float(x)


def build_panel(codes=None):
    cons = get_constituents()
    if codes is None:
        codes = cons["code"].tolist()
    name_map = dict(zip(cons["code"], cons["name"]))

    # ---- 财报库：code -> {quarter: 记录字典} ----
    fin, eps_cum, ocf_cum = {}, {}, {}
    for q in quarter_ends():
        p = DATA / f"yjbb_{q}.parquet"
        if not p.exists():
            continue
        df = pd.read_parquet(p)
        df["股票代码"] = df["股票代码"].astype(str)
        for rec in df.to_dict("records"):
            c = rec["股票代码"]
            fin.setdefault(c, {})[q] = rec
            eps_cum.setdefault(c, {})[q] = _num(rec["每股收益"])
            ocf_cum.setdefault(c, {})[q] = _num(rec["每股经营现金流量"])

    def _ttm(cum, c, q):
        e = cum.get(c, {})
        y, m = int(q[:4]), int(q[4:6])
        cur = e.get(q)
        if cur is None:
            return None
        if m == 12:
            return cur
        prev_annual = e.get(f"{y-1}1231")
        prev_same = e.get(f"{y-1}{q[4:]}")
        if prev_annual is None or prev_same is None:
            return None
        return cur + prev_annual - prev_same

    def eps_ttm(c, q):
        return _ttm(eps_cum, c, q)

    def ocf_ttm(c, q):
        return _ttm(ocf_cum, c, q)

    # ---- 行情 ----
    raw, hfq = {}, {}
    for c in codes:
        pr = DATA / "hist_raw" / f"{c}.parquet"
        pf = DATA / "hist_hfq" / f"{c}.parquet"
        if not (pr.exists() and pf.exists()):
            continue
        dr = pd.read_parquet(pr)
        df_ = pd.read_parquet(pf)
        dr["日期"] = pd.to_datetime(dr["日期"])
        df_["日期"] = pd.to_datetime(df_["日期"])
        raw[c] = dr.set_index("日期").sort_index()
        hfq[c] = df_.set_index("日期").sort_index()

    month_ends = pd.date_range("2019-01-31", "2026-11-30", freq="ME")
    rows = []
    for t in month_ends:
        t2 = t + pd.offsets.MonthEnd(1)
        t3 = t + pd.offsets.MonthEnd(3)
        t6 = t + pd.offsets.MonthEnd(6)
        for c, dr in raw.items():
            i = dr.index.searchsorted(t, side="right") - 1
            if i < 0 or (t - dr.index[i]).days > 10:
                continue  # 停牌/无近期成交
            hc = hfq[c]
            j = hc.index.searchsorted(t, side="right") - 1
            if j < 0 or (t - hc.index[j]).days > 10:
                continue
            p_raw = float(dr.iloc[i]["收盘"])
            p_hfq_t = float(hc.iloc[j]["收盘"])
            if p_raw <= 0 or p_hfq_t <= 0:
                continue

            def fwd(target):
                k = hc.index.searchsorted(target, side="right") - 1
                if k < 0 or (target - hc.index[k]).days > 10:
                    return None
                p = float(hc.iloc[k]["收盘"])
                return p / p_hfq_t - 1.0 if p > 0 else None

            fwd_ret = fwd(t2)  # 允许缺失（不再以未来可交易为选股条件）

            usable = [q for q in fin.get(c, {}) if AVAIL[q] <= t]
            if not usable:
                continue
            q = max(usable)
            r = fin[c][q]
            bps = _num(r["每股净资产"])
            eps = _num(r["每股收益"])
            ocf = _num(r["每股经营现金流量"])
            e_ttm = eps_ttm(c, q)
            o_ttm = ocf_ttm(c, q)
            rows.append({
                "date": t, "code": c, "name": name_map.get(c, r["股票简称"]),
                "industry": r["所处行业"], "report_q": q,
                "price": p_raw, "fwd_ret_1m": fwd_ret,
                "fwd_ret_3m": fwd(t3), "fwd_ret_6m": fwd(t6),
                "roe": _num(r["净资产收益率"]),
                "rev_growth": _num(r[REV_G]),
                "profit_growth": _num(r[PROFIT_G]),
                "gross_margin": _num(r["销售毛利率"]),
                "cash_quality": (ocf / eps) if (eps is not None and eps > 0 and ocf is not None) else None,
                "cash_quality_ttm": (o_ttm / e_ttm) if (e_ttm is not None and e_ttm > 0 and o_ttm is not None) else None,
                "pb": p_raw / bps if (bps is not None and bps > 0) else None,
                "pe_ttm": p_raw / e_ttm if (e_ttm is not None and e_ttm > 0) else None,
                "turnover": _num(dr.iloc[i]["换手率"]),
            })

    panel = pd.DataFrame(rows)
    DATA.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(DATA / "panel.parquet", index=False)
    print(f"[面板] {len(panel)} 行（股票-月），{panel['code'].nunique()} 只，"
          f"{panel['date'].min().date()} ~ {panel['date'].max().date()}", flush=True)
    print("[面板] 因子缺失率:", flush=True)
    for col in ["roe", "rev_growth", "profit_growth", "gross_margin", "cash_quality", "cash_quality_ttm", "pb", "pe_ttm"]:
        print(f"  {col:<14} {panel[col].isna().mean()*100:.1f}%", flush=True)
    return panel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--panel-only", action="store_true")
    args = ap.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    if args.panel_only:
        build_panel()
        return
    cons, codes = collect(args.limit)
    build_panel(codes)


if __name__ == "__main__":
    main()