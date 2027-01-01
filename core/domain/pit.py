"""PIT（point-in-time）口径：法定披露截止日、最新报告期、TTM 折算。

纯函数，无 IO。原先散落在 core/pipeline.py 与 pipelines/screen.py（各一份 TTM 实现），
Phase 2 收敛到此，消除「研究与生产各算一遍 TTM」的漂移风险。
"""
from datetime import datetime

import pandas as pd


def avail_date(q):
    """报告期 q（YYYYMMDD）→ 法定披露截止日：该日之后该期财务数据才可用。

    一季报/年报 5-1、中报 9-1、三季报 11-1。
    """
    y, m = int(q[:4]), int(q[4:6])
    if m == 3:
        return pd.Timestamp(y, 5, 1)
    if m == 6:
        return pd.Timestamp(y, 9, 1)
    if m == 9:
        return pd.Timestamp(y, 11, 1)
    return pd.Timestamp(y + 1, 5, 1)


def latest_report_date(today=None):
    """截至 today 已过法定披露截止日的最新报告期（YYYYMMDD）。

    同日多期可用时取披露截止日更晚者，仍相同则取报告期更晚者。
    """
    today = today or datetime.now().date()
    y, m = today.year, today.month
    cands = []
    for yy in (y - 1, y):
        for mm, dd, am, ay in [(3, 31, 5, yy), (6, 30, 9, yy), (9, 30, 11, yy), (12, 31, 5, yy + 1)]:
            if (ay, am) <= (y, m):
                cands.append((f"{yy}{mm:02d}{dd}", (ay, am)))
    return max(cands, key=lambda x: (x[1], x[0]))[0]


def ttm_value(cum, code, q):
    """由累计值字典 cum（{code: {报告期: 累计值}}）折算 code 在 q 期的 TTM 值。

    年报期（12 月）累计值即 TTM；其余期间 = 当期累计 + 上年年报 − 上年同期累计。
    任一环节缺失返回 None（不猜测、不回填）。
    """
    e = cum.get(code, {})
    y, m = int(q[:4]), int(q[4:6])
    cur = e.get(q)
    if cur is None:
        return None
    if m == 12:
        return cur
    pa, ps = e.get(f"{y - 1}1231"), e.get(f"{y - 1}{q[4:]}")
    if pa is None or ps is None:
        return None
    return cur + pa - ps
