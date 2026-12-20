"""因子层：横截面标准化打分。

用百分位排名而非原始值：对极值稳健（扭亏股利润增速可达几千 %，
原始值加权会被单个异常值主导）。排名后 0-1 均匀分布，可直接加权。
"""
import pandas as pd


def rank_score(df, weights, lower_is_better):
    """对每个因子做横截面百分位排名，加权合成综合得分。

    要求所有因子列无缺失（主流程先剔除缺失行），返回含各因子分与综合分的 DataFrame。
    """
    scores = pd.DataFrame(index=df.index)
    for factor in weights:
        r = df[factor].rank(pct=True)
        if factor in lower_is_better:
            r = 1.0 - r
        scores[f"score_{factor}"] = r
    composite = sum(scores[f"score_{f}"] * w for f, w in weights.items())
    scores["composite"] = composite
    return scores