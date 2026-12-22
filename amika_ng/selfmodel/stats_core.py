"""纯 NumPy 统计分析内核（从上层 ``amika_ng.research.stats`` 并入自研主核）。

不依赖 scipy/statsmodels：描述统计、分布分位数/p 值、t 检验、方差分析、卡方、
相关、OLS、Bootstrap 置信区间与样本量估算。
"""
from __future__ import annotations

"""Amika 本地统计分析引擎（独立科研能力的基础：不依赖 scipy/statsmodels，纯 math + numpy 手写）。

覆盖：描述统计、正态/t 分布分位数与 p 值（正则化不完全 Beta 函数的连分式实现）、
单样本 / 配对 / Welch 双样本 t 检验、单因素方差分析、卡方独立性检验、Pearson / Spearman 相关、
OLS 多元线性回归（系数、标准误、t、p、R²、调整 R²）、Cohen's d、Bootstrap 置信区间、
统计功效与样本量估算。所有函数返回统一的中文可读字典。
"""

import math
from typing import Callable, Optional

import numpy as np


# ---------------------------------------------------------------------------- 分布函数
def _betacf(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数的连分式（Lentz 算法）。"""
    MAXIT, EPS, FPMIN = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return h


def betai(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a, b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    bt = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """标准正态分位数（二分法，精度 1e-10，无第三方依赖）。"""
    if not (0.0 < p < 1.0):
        raise ValueError("p 必须在 (0,1) 之间")
    lo, hi = -40.0, 40.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def t_cdf(t: float, df: float) -> float:
    x = df / (df + t * t)
    p = 0.5 * betai(df / 2.0, 0.5, x)
    return 1.0 - p if t > 0 else p


def t_two_sided_p(t: float, df: float) -> float:
    if df <= 0 or not math.isfinite(t):
        return float("nan")
    x = df / (df + t * t)
    return max(0.0, min(1.0, betai(df / 2.0, 0.5, x)))


def f_sf(f: float, df1: float, df2: float) -> float:
    """F 分布的生存函数 P(F>f) using I_{df2/(df2+df1 f)}(df2/2, df1/2)。"""
    if f <= 0:
        return 1.0
    x = df2 / (df2 + df1 * f)
    return max(0.0, min(1.0, betai(df2 / 2.0, df1 / 2.0, x)))


def _arr(values) -> np.ndarray:
    a = np.asarray(values, dtype=np.float64).ravel()
    return a[np.isfinite(a)]


# ---------------------------------------------------------------------------- 描述统计
def describe(values) -> dict:
    a = _arr(values)
    n = int(a.size)
    if n == 0:
        return {"n": 0, "mean": None, "std": None, "median": None, "min": None, "max": None, "q1": None, "q3": None, "se": None}
    std = float(np.std(a, ddof=1)) if n > 1 else 0.0
    return {
        "n": n, "mean": round(float(np.mean(a)), 6), "std": round(std, 6),
        "median": round(float(np.median(a)), 6), "min": round(float(np.min(a)), 6),
        "max": round(float(np.max(a)), 6), "q1": round(float(np.percentile(a, 25)), 6),
        "q3": round(float(np.percentile(a, 75)), 6), "se": round(std / math.sqrt(n), 6) if n else 0.0,
    }


def _sig(p: Optional[float], alpha: float = 0.05) -> Optional[bool]:
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return None
    return bool(p < alpha)


def interpret_p(p: Optional[float]) -> str:
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return "无法计算"
    if p < 0.001:
        return "极显著 (p<0.001)"
    if p < 0.01:
        return "高度显著 (p<0.01)"
    if p < 0.05:
        return "显著 (p<0.05)"
    return "不显著 (p≥0.05)"


def cohen_d(a, b) -> float:
    x, y = _arr(a), _arr(b)
    n1, n2 = x.size, y.size
    if n1 < 2 or n2 < 2:
        return float("nan")
    pooled = math.sqrt(((n1 - 1) * float(np.var(x, ddof=1)) + (n2 - 1) * float(np.var(y, ddof=1))) / (n1 + n2 - 2))
    if pooled == 0:
        return 0.0
    return float((np.mean(x) - np.mean(y)) / pooled)


def _t_ci(diff: float, se: float, df: float, alpha: float = 0.05) -> list:
    """t 分布双侧置信区间（用 t_cdf 反查临界值：二分法）。"""
    if se <= 0 or df <= 0:
        return [round(diff, 6), round(diff, 6)]
    lo, hi = 0.0, 1e4
    target = 1.0 - alpha / 2.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < target:
            lo = mid
        else:
            hi = mid
    tc = 0.5 * (lo + hi)
    return [round(diff - tc * se, 6), round(diff + tc * se, 6)]


# ---------------------------------------------------------------------------- 检验
def one_sample_ttest(values, mu: float = 0.0, alpha: float = 0.05) -> dict:
    x = _arr(values)
    n = int(x.size)
    if n < 2:
        return {"test": "one_sample_t", "n": n, "error": "样本量不足（至少 2 个观测）"}
    m, sd = float(np.mean(x)), float(np.std(x, ddof=1))
    se = sd / math.sqrt(n)
    if se == 0:
        return {"test": "one_sample_t", "n": n, "mean": m, "t": None, "df": n - 1, "p": None, "note": "方差为 0，无法做 t 检验"}
    t = (m - mu) / se
    p = t_two_sided_p(t, n - 1)
    return {"test": "one_sample_t", "n": n, "mean": round(m, 6), "mu": mu, "t": round(t, 4), "df": n - 1,
            "p": round(p, 6), "p_text": interpret_p(p), "significant": _sig(p, alpha), "alpha": alpha,
            "mean_diff": round(m - mu, 6), "ci95": _t_ci(m - mu, se, n - 1, alpha),
            "cohen_d": round((m - mu) / sd, 4), "conclusion": _concl(p, alpha, f"样本均值 {m:.4f} 与 {mu} 存在显著差异" if p < alpha else f"未发现样本均值与 {mu} 有显著差异")}


def welch_ttest(a, b, alpha: float = 0.05) -> dict:
    x, y = _arr(a), _arr(b)
    n1, n2 = int(x.size), int(y.size)
    if n1 < 2 or n2 < 2:
        return {"test": "welch_t", "error": "每组至少需要 2 个观测", "n1": n1, "n2": n2}
    m1, m2 = float(np.mean(x)), float(np.mean(y))
    v1, v2 = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
    se2 = v1 / n1 + v2 / n2
    diff = m1 - m2
    if se2 <= 0:
        return {"test": "welch_t", "n1": n1, "n2": n2, "mean1": round(m1, 6), "mean2": round(m2, 6),
                "error": "两组方差均为 0，无法进行 t 检验"}
    t = diff / math.sqrt(se2)
    df = (se2 ** 2) / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    p = t_two_sided_p(t, df)
    d = cohen_d(x, y)
    se = math.sqrt(se2)
    return {"test": "welch_t", "n1": n1, "n2": n2, "mean1": round(m1, 6), "mean2": round(m2, 6),
            "std1": round(math.sqrt(v1), 6), "std2": round(math.sqrt(v2), 6), "mean_diff": round(diff, 6),
            "t": round(t, 4), "df": round(df, 2), "p": round(p, 6), "p_text": interpret_p(p),
            "significant": _sig(p, alpha), "alpha": alpha, "cohen_d": round(d, 4),
            "effect_size_text": _effect_text(d), "ci95_diff": _t_ci(diff, se, df, alpha),
            "conclusion": _concl(p, alpha, f"两组均值差异 {diff:.4f} 统计显著" if p < alpha else "两组均值差异不显著")}


def paired_ttest(a, b, alpha: float = 0.05) -> dict:
    x, y = _arr(a), _arr(b)
    if x.size != y.size:
        n = min(x.size, y.size)
        x, y = x[:n], y[:n]
    if x.size < 2:
        return {"test": "paired_t", "error": "配对样本不足"}
    d = x - y
    r = one_sample_ttest(d, 0.0, alpha)
    r["test"] = "paired_t"
    r["mean_diff"] = round(float(np.mean(d)), 6)
    return r


def anova_oneway(*groups, alpha: float = 0.05) -> dict:
    gs = [_arr(g) for g in groups]
    gs = [g for g in gs if g.size > 0]
    k = len(gs)
    if k < 2 or any(g.size < 2 for g in gs):
        return {"test": "anova_oneway", "error": "至少需要 2 组、每组至少 2 个观测", "groups": k}
    n = sum(g.size for g in gs)
    grand = float(np.mean(np.concatenate(gs)))
    ss_between = sum(g.size * (float(np.mean(g)) - grand) ** 2 for g in gs)
    ss_within = sum(float(np.sum((g - np.mean(g)) ** 2)) for g in gs)
    df1, df2 = k - 1, n - k
    msb, msw = ss_between / df1, ss_within / df2 if df2 > 0 else float("nan")
    if msw == 0 or not math.isfinite(msw):
        return {"test": "anova_oneway", "groups": k, "n": n, "error": "组内方差为 0，无法计算 F"}
    f = msb / msw
    p = f_sf(f, df1, df2)
    eta2 = ss_between / (ss_between + ss_within) if (ss_between + ss_within) > 0 else 0.0
    return {"test": "anova_oneway", "groups": k, "n": n, "means": [round(float(np.mean(g)), 6) for g in gs],
            "F": round(f, 4), "df_between": df1, "df_within": df2, "p": round(p, 6), "p_text": interpret_p(p),
            "significant": _sig(p, alpha), "alpha": alpha, "eta_squared": round(eta2, 4),
            "conclusion": _concl(p, alpha, "各组均值之间存在显著差异（可进一步做事后两两比较）" if p < alpha else "各组均值之间没有显著差异")}


def chi_square(table, alpha: float = 0.05) -> dict:
    t = np.asarray(table, dtype=np.float64)
    if t.ndim != 2 or t.shape[0] < 2 or t.shape[1] < 2:
        return {"test": "chi_square", "error": "列联表至少应为 2x2"}
    if (t < 0).any():
        return {"test": "chi_square", "error": "列联表不能有负数"}
    rs, cs = t.sum(axis=1, keepdims=True), t.sum(axis=0, keepdims=True)
    total = float(t.sum())
    if total <= 0:
        return {"test": "chi_square", "error": "列联表为空"}
    expected = rs @ cs / total
    chi2 = float(np.sum((t - expected) ** 2 / np.where(expected > 0, expected, np.nan)))
    if not math.isfinite(chi2):
        return {"test": "chi_square", "error": "期望频数为 0，无法计算卡方"}
    df = (t.shape[0] - 1) * (t.shape[1] - 1)
    # 卡方生存函数：Q(df/2, chi2/2)，整数 df 时直接求和（精确）
    if df % 2 == 0:
        k = df // 2
        p = math.exp(-chi2 / 2.0) * sum((chi2 / 2.0) ** j / math.factorial(j) for j in range(k))
    else:
        # 奇数自由度 df=2k+1：Q = 2(1-Φ(√x)) + √(2x/π)·e^{-x/2} · Σ_{j=0}^{k-1} (x/2)^j / (2j+1)!!
        k = (df - 1) // 2
        series = 0.0
        term = 1.0
        for j in range(k):
            if j > 0:
                term *= (chi2 / 2.0) / (2 * j + 1)
            series += term
        p = 2.0 * (1.0 - norm_cdf(math.sqrt(chi2))) + math.sqrt(2.0 * chi2 / math.pi) * math.exp(-chi2 / 2.0) * series
    p = max(0.0, min(1.0, p))
    n = total
    v = math.sqrt(chi2 / (n * (min(t.shape) - 1))) if n > 0 else 0.0
    return {"test": "chi_square", "chi2": round(chi2, 4), "df": df, "p": round(p, 6), "p_text": interpret_p(p),
            "significant": _sig(p, alpha), "alpha": alpha, "cramers_v": round(v, 4), "n": int(n),
            "min_expected": round(float(expected.min()), 3),
            "warning": "存在期望频数 <5 的格子，卡方近似可能不可靠" if float(expected.min()) < 5 else "",
            "conclusion": _concl(p, alpha, "行变量与列变量存在显著关联" if p < alpha else "未发现行变量与列变量显著关联")}


def _rankdata(a: np.ndarray) -> np.ndarray:
    order = np.argsort(a, kind="mergesort")
    ranks = np.empty(a.size, dtype=np.float64)
    sa = a[order]
    i = 0
    while i < a.size:
        j = i
        while j + 1 < a.size and sa[j + 1] == sa[i]:
            j += 1
        avg = 0.5 * (i + j) + 1.0
        ranks[order[i:j + 1]] = avg
        i = j + 1
    return ranks


def pearson(x, y, alpha: float = 0.05) -> dict:
    a, b = _arr(x), _arr(y)
    n = min(a.size, b.size)
    a, b = a[:n], b[:n]
    if n < 3:
        return {"test": "pearson", "error": "至少需要 3 对观测"}
    if float(np.std(a)) == 0 or float(np.std(b)) == 0:
        return {"test": "pearson", "error": "变量方差为 0，无法计算相关"}
    r = float(np.corrcoef(a, b)[0, 1])
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        return {"test": "pearson", "n": n, "r": round(r, 4), "p": 0.0, "p_text": interpret_p(0.0), "significant": True,
                "r_squared": 1.0, "conclusion": "完全线性相关"}
    t = r * math.sqrt((n - 2) / (1.0 - r * r))
    p = t_two_sided_p(t, n - 2)
    return {"test": "pearson", "n": n, "r": round(r, 4), "r_squared": round(r * r, 4), "t": round(t, 4), "df": n - 2,
            "p": round(p, 6), "p_text": interpret_p(p), "significant": _sig(p, alpha), "alpha": alpha,
            "conclusion": _concl(p, alpha, f"存在{'正' if r > 0 else '负'}相关 (r={r:.3f})" if p < alpha else "未发现显著线性相关")}


def spearman(x, y, alpha: float = 0.05) -> dict:
    a, b = _arr(x), _arr(y)
    n = min(a.size, b.size)
    if n < 3:
        return {"test": "spearman", "error": "至少需要 3 对观测"}
    r = pearson(_rankdata(a[:n]), _rankdata(b[:n]), alpha)
    r["test"] = "spearman"
    r["rho"] = r.get("r")
    return r


def ols(x, y) -> dict:
    """普通最小二乘线性回归（带截距）。x: (n,) 或 (n,k)；y: (n,)。"""
    yv = _arr(y)
    xv = np.asarray(x, dtype=np.float64)
    if xv.ndim == 1:
        xv = xv[:, None]
    n = min(xv.shape[0], yv.size)
    xv, yv = xv[:n], yv[:n]
    k = xv.shape[1]
    if n <= k + 1:
        return {"test": "ols", "error": f"样本量不足（n={n}, 自变量 k={k}，至少需要 n>k+1）"}
    X = np.column_stack([np.ones(n), xv])
    p = k + 1
    try:
        xtx_inv = np.linalg.inv(X.T @ X)
    except np.linalg.LinAlgError:
        return {"test": "ols", "error": "设计矩阵奇异（自变量之间存在完全共线性）"}
    beta = xtx_inv @ X.T @ yv
    resid = yv - X @ beta
    rss = float(resid @ resid)
    tss = float(np.sum((yv - np.mean(yv)) ** 2))
    df_resid = n - p
    sigma2 = rss / df_resid if df_resid > 0 else float("nan")
    se = np.sqrt(np.maximum(np.diag(xtx_inv) * sigma2, 0.0)) if df_resid > 0 else np.full(p, float("nan"))
    tvals = [float(b / s) if s > 0 else float("nan") for b, s in zip(beta, se)]
    pvals = [round(t_two_sided_p(t, df_resid), 6) if math.isfinite(t) else None for t in tvals]
    r2 = 1.0 - rss / tss if tss > 0 else float("nan")
    adj = 1.0 - (1.0 - r2) * (n - 1) / df_resid if df_resid > 0 and math.isfinite(r2) else float("nan")
    names = ["intercept"] + [f"x{i + 1}" for i in range(k)]
    return {
        "test": "ols", "n": n, "n_predictors": k, "df_resid": df_resid, "r_squared": round(r2, 4),
        "adj_r_squared": round(adj, 4), "f_stat": round((r2 / k) / ((1 - r2) / df_resid), 4) if df_resid > 0 and r2 < 1 else None,
        "coefficients": [{"name": nm, "coef": round(float(b), 6), "se": round(float(s), 6), "t": round(t, 4) if math.isfinite(t) else None, "p": pv} for nm, b, s, t, pv in zip(names, beta, se, tvals, pvals)],
        "rmse": round(math.sqrt(rss / n), 6),
        "conclusion": f"模型解释了 {r2 * 100:.1f}% 的因变量方差" if math.isfinite(r2) else "无法评估",
    }


def bootstrap_ci(values, stat_fn: Optional[Callable] = None, *, n_boot: int = 2000, alpha: float = 0.05, seed: int = 42) -> dict:
    a = _arr(values)
    if a.size < 2:
        return {"error": "样本量不足"}
    stat_fn = stat_fn or (lambda v: float(np.mean(v)))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, a.size, size=(n_boot, a.size))
    samples = np.array([stat_fn(a[row]) for row in idx])
    lo, hi = np.percentile(samples, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return {"test": "bootstrap", "n": int(a.size), "n_boot": n_boot, "estimate": round(float(stat_fn(a)), 6),
            "ci_low": round(float(lo), 6), "ci_high": round(float(hi), 6), "confidence": round(1 - alpha, 4)}


# ---------------------------------------------------------------------------- 功效与样本量
def sample_size_two_means(effect_size: float, alpha: float = 0.05, power: float = 0.8) -> dict:
    d = abs(float(effect_size))
    if d <= 0:
        return {"error": "效应量必须大于 0"}
    z_a = norm_ppf(1 - alpha / 2)
    z_b = norm_ppf(power)
    n = 2.0 * ((z_a + z_b) / d) ** 2
    n_int = int(math.ceil(n))
    return {"method": "两独立样本均值比较（正态近似）", "effect_size_d": d, "alpha": alpha, "power": power,
            "n_per_group": n_int, "n_total": n_int * 2, "formula": "n/组 = 2·(z_{1-α/2}+z_power)²/d²"}


def sample_size_two_proportions(p1: float, p2: float, alpha: float = 0.05, power: float = 0.8) -> dict:
    if not (0 < p1 < 1 and 0 < p2 < 1) or p1 == p2:
        return {"error": "p1、p2 必须在 (0,1) 内且不相等"}
    z_a = norm_ppf(1 - alpha / 2)
    z_b = norm_ppf(power)
    pbar = (p1 + p2) / 2.0
    num = (z_a * math.sqrt(2 * pbar * (1 - pbar)) + z_b * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2
    n = num / ((p1 - p2) ** 2)
    n_int = int(math.ceil(n))
    return {"method": "两独立样本率比较（正态近似）", "p1": p1, "p2": p2, "alpha": alpha, "power": power,
            "n_per_group": n_int, "n_total": n_int * 2}


def _effect_text(d: float) -> str:
    a = abs(d)
    if not math.isfinite(a):
        return "未知"
    if a < 0.2:
        return "极小效应 (|d|<0.2)"
    if a < 0.5:
        return "小效应 (0.2≤|d|<0.5)"
    if a < 0.8:
        return "中等效应 (0.5≤|d|<0.8)"
    return "大效应 (|d|≥0.8)"


def _concl(p: float, alpha: float, sig_text: str) -> str:
    return f"{interpret_p(p)}：{sig_text if p < alpha else '未达到显著性水平，不能拒绝原假设。'}"


# ---------------------------------------------------------------------------- 自动选择检验
def auto_test(a, b=None, *, alpha: float = 0.05) -> dict:
    """两个数值样本 → Welch t 检验 + 描述统计 + 效应量；单个样本 → 描述统计。"""
    if b is None:
        return {"test": "describe", "describe": describe(a)}
    x, y = _arr(a), _arr(b)
    return {"test": "welch_t", "describe_a": describe(x), "describe_b": describe(y), **welch_ttest(x, y, alpha)}