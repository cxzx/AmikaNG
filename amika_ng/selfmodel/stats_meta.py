"""高级统计内核：元分析、多重比较校正、非参数检验、蒙特卡洛功效模拟（自研 NumPy 主核）。

纯 math + numpy 手写，不依赖 scipy/statsmodels；元分析同时给出固定效应与随机效应（DerSimonian–Laird）
合并结果、异质性 Q / I² / τ²、预测区间、森林图文本与结构化数据。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from . import stats_core as _stats


# ---------------------------------------------------------------------------- 分布辅助
def _gammainc_q(a: float, x: float) -> float:
    """正则化上不完全伽马函数 Q(a, x)。"""
    if x <= 0:
        return 1.0
    if x < a + 1.0:
        ap, summ, delta = a, 1.0 / a, 1.0 / a
        for _ in range(300):
            ap += 1.0
            delta *= x / ap
            summ += delta
            if abs(delta) < abs(summ) * 1e-15:
                break
        return max(0.0, 1.0 - summ * math.exp(-x + a * math.log(x) - math.lgamma(a)))
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 300):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < 1e-15:
            break
    return max(0.0, min(1.0, math.exp(-x + a * math.log(x) - math.lgamma(a)) * h))


def chi2_sf(x: float, df: float) -> float:
    """卡方分布上尾概率 P(χ²_df ≥ x)。"""
    if df <= 0:
        return float("nan")
    if x <= 0:
        return 1.0
    return _gammainc_q(df / 2.0, x / 2.0)


def _t_ppf(p: float, df: float) -> float:
    """t 分布分位数（对 t_cdf 二分，足够精确）。"""
    if df <= 0:
        return float("nan")
    lo, hi = -1e3, 1e3
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if _stats.t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _p_text(p: Optional[float]) -> str:
    return _stats.interpret_p(p) if p is not None else ""


# ---------------------------------------------------------------------------- 元分析
def pool_effects(effects, ses, *, labels=None, model: str = "auto", alpha: float = 0.05,
                 measure: str = "generic") -> dict:
    """合并多个独立研究的效应量（每个研究给出效应值 effect 与标准误 se）。

    measure: generic（原始/标准化均值差）/ correlation（Pearson r，内部 Fisher z 变换）/ odds_ratio（ln OR）/ log（已取对数）。
    model: fixed / random / auto（auto：I²≥50% 或 Q 检验 p<0.10 用随机效应，否则固定效应）。
    """
    y = [float(v) for v in (effects or [])]
    se = [float(v) for v in (ses or [])]
    if len(y) < 1 or len(y) != len(se):
        return {"test": "meta", "error": "effects 与 ses 长度必须一致且非空"}
    if any(s <= 0 or not math.isfinite(s) for s in se) or any(not math.isfinite(v) for v in y):
        return {"test": "meta", "error": "标准误必须为正的有限数，效应值必须有限"}
    k = len(y)
    labs = [str(x) for x in (labels or [])][:k]
    labs += [f"Study {i + 1}" for i in range(len(labs), k)]

    def back(v: float) -> float:
        return math.tanh(v) if measure == "correlation" else (math.exp(v) if measure == "odds_ratio" else v)

    # 固定效应
    w = [1.0 / (s * s) for s in se]
    sw = sum(w)
    fe = sum(wi * yi for wi, yi in zip(w, y)) / sw
    se_fe = math.sqrt(1.0 / sw)
    Q = sum(wi * (yi - fe) ** 2 for wi, yi in zip(w, y))
    df = k - 1
    p_q = 1.0 if df <= 0 else chi2_sf(Q, df)
    i2 = 0.0 if df <= 0 or Q <= 0 else max(0.0, (Q - df) / Q) * 100.0
    C = sw - sum(wi * wi for wi in w) / sw
    tau2 = 0.0 if df <= 0 or C <= 0 else max(0.0, (Q - df) / C)

    # 随机效应（DerSimonian–Laird）
    wr = [1.0 / (s * s + tau2) for s in se]
    swr = sum(wr)
    re = sum(wi * yi for wi, yi in zip(wr, y)) / swr
    se_re = math.sqrt(1.0 / swr)

    zc = _stats.norm_ppf(1.0 - alpha / 2.0)
    out_fixed = _pool_summary(fe, se_fe, zc, back, measure)
    out_random = _pool_summary(re, se_re, zc, back, measure)

    if model == "auto":
        chosen = "random" if (k > 1 and (i2 >= 50.0 or p_q < 0.10)) else "fixed"
    else:
        chosen = "random" if str(model).lower().startswith("rand") else "fixed"
    main = out_random if chosen == "random" else out_fixed

    pred = None
    if k >= 3:
        tcrit = _t_ppf(1.0 - alpha / 2.0, k - 2)
        tcrit = tcrit if math.isfinite(tcrit) else 1.96
        half = tcrit * math.sqrt(tau2 + se_re ** 2)
        pred = [re - half, re + half]

    studies = []
    for i in range(k):
        z = y[i] / se[i]
        p_i = 2.0 * (1.0 - _stats.norm_cdf(abs(z)))
        studies.append({
            "label": labs[i], "effect": back(y[i]), "se": se[i],
            "ci": [back(y[i] - zc * se[i]), back(y[i] + zc * se[i])],
            "p": p_i, "weight_fixed": w[i] / sw, "weight_random": wr[i] / swr,
        })
    significant = main["p"] is not None and main["p"] < alpha
    concl = ("合并效应显著" if significant else "合并效应不显著") + f"（{chosen} 模型，p={main['p']:.4g}）；异质性 I²={i2:.1f}%"
    return {
        "test": "meta", "measure": measure, "k": k, "model": chosen,
        "alpha": alpha, "fixed": out_fixed, "random": out_random,
        "Q": Q, "df": df, "p_q": p_q, "i2": i2, "tau2": tau2,
        "prediction_interval": pred, "studies": studies,
        "estimate": main["estimate"], "se": main["se"], "ci": main["ci"], "p": main["p"],
        "conclusion": concl,
    }


def _pool_summary(est: float, se: float, zc: float, back, measure: str) -> dict:
    z = est / se if se > 0 else float("nan")
    p = 2.0 * (1.0 - _stats.norm_cdf(abs(z))) if math.isfinite(z) else None
    return {
        "estimate": back(est), "se": se, "z": z, "p": p, "p_text": _p_text(p),
        "ci": [back(est - zc * se), back(est + zc * se)],
        "estimate_raw": est,
    }


def format_meta(res: dict) -> str:
    if not isinstance(res, dict) or res.get("error"):
        return f"元分析失败：{(res or {}).get('error')}"
    m = res
    main = m["random"] if m["model"] == "random" else m["fixed"]
    lines = [
        f"元分析（k={m['k']}，{m['measure']}，{m['model']} 模型）：合并效应={main['estimate']:.4g}，"
        f"SE={main['se']:.4g}，{int((1 - m['alpha']) * 100)}% CI [{main['ci'][0]:.4g}, {main['ci'][1]:.4g}]，"
        f"z={main['z']:.4g}，p={main['p']:.4g}（{main['p_text']}）",
        f"  异质性：Q({m['df']})={m['Q']:.4g}，p={m['p_q']:.4g}，I²={m['i2']:.1f}%，τ²={m['tau2']:.4g}；"
        f"固定效应估计={m['fixed']['estimate']:.4g} [{m['fixed']['ci'][0]:.4g}, {m['fixed']['ci'][1]:.4g}]；"
        f"随机效应估计={m['random']['estimate']:.4g} [{m['random']['ci'][0]:.4g}, {m['random']['ci'][1]:.4g}]",
    ]
    if m.get("prediction_interval"):
        pi = m["prediction_interval"]
        lines.append(f"  预测区间（95%）：[{pi[0]:.4g}, {pi[1]:.4g}]")
    for s in m.get("studies") or []:
        lines.append(f"  - {s['label']}: {s['effect']:.4g} [{s['ci'][0]:.4g}, {s['ci'][1]:.4g}]  权重(固定/随机)={s['weight_fixed'] * 100:.1f}%/{s['weight_random'] * 100:.1f}%")
    lines.append(f"  结论：{m['conclusion']}")
    return "\n".join(lines)


def forest_text(res: dict, width: int = 50) -> str:
    """把元分析结果画成等宽文本森林图（零依赖，可放进报告/终端）。"""
    if not isinstance(res, dict) or res.get("error") or not res.get("studies"):
        return ""
    studies = res["studies"]
    main = res["random"] if res["model"] == "random" else res["fixed"]
    lo = min(min(s["ci"][0] for s in studies), main["ci"][0])
    hi = max(max(s["ci"][1] for s in studies), main["ci"][1])
    span = (hi - lo) or 1.0

    def pos(v: float) -> int:
        return int(round((v - lo) / span * (width - 1)))

    rows = []
    for s in studies:
        line = [" "] * width
        a, b, c = pos(s["ci"][0]), pos(s["effect"]), pos(s["ci"][1])
        for i in range(a, b + 1):
            line[i] = "-"
        line[b] = "*"
        for i in range(b + 1, c + 1):
            line[i] = "-"
        rows.append((f"{s['label'][:14]:<14}", "".join(line), f"{s['effect']:.2g} [{s['ci'][0]:.2g},{s['ci'][1]:.2g}]"))
    line = [" "] * width
    a, c = pos(main["ci"][0]), pos(main["ci"][1])
    for i in range(a, c + 1):
        line[i] = "="
    line[pos(main["estimate"])] = "#"
    rows.append(("合并效应".ljust(14), "".join(line), f"{main['estimate']:.3g} [{main['ci'][0]:.3g},{main['ci'][1]:.3g}]"))
    scale = f"{lo:.3g} {' ' * max(0, width - 16)} {hi:.3g}"
    return "\n".join(f"{lab} |{bar}| {val}" for lab, bar, val in rows) + f"\n{'':16} {scale}"


# ---------------------------------------------------------------------------- 多重比较校正
def multiple_comparisons(pvals, *, method: str = "bh", alpha: float = 0.05) -> dict:
    """多重比较校正：bh（Benjamini–Hochberg FDR）、by（Benjamini–Yekutieli）、holm、bonferroni。"""
    p = [float(v) for v in (pvals or [])]
    if not p:
        return {"test": "multiple", "error": "pvals 为空"}
    if any(v < 0 or v > 1 or not math.isfinite(v) for v in p):
        return {"test": "multiple", "error": "p 值必须在 [0,1] 内"}
    m = len(p)
    method = str(method or "bh").lower()
    order = sorted(range(m), key=lambda i: p[i])
    adj = [0.0] * m
    if method == "bonferroni":
        adj = [min(1.0, v * m) for v in p]
    elif method == "holm":
        running = 0.0
        for rank, i in enumerate(order):
            running = max(running, min(1.0, (m - rank) * p[i]))
            adj[i] = running
    elif method in ("bh", "fdr", "by"):
        c_m = sum(1.0 / (i + 1) for i in range(m)) if method == "by" else 1.0
        prev = 1.0
        for rank in range(m - 1, -1, -1):
            i = order[rank]
            val = min(prev, p[i] * m * c_m / (rank + 1))
            adj[i] = min(1.0, max(0.0, val))
            prev = adj[i]
    else:
        return {"test": "multiple", "error": f"未知方法: {method}（可选 bh/by/holm/bonferroni）"}
    rejected = [a < alpha for a in adj]
    n_rej = sum(1 for r in rejected if r)
    return {
        "test": "multiple", "method": method, "m": m, "alpha": alpha,
        "pvals": p, "adjusted": adj, "rejected": rejected, "n_rejected": n_rej,
        "conclusion": f"{method.upper()} 校正后 {n_rej}/{m} 个检验显著（α={alpha}）；原始显著 {sum(1 for v in p if v < alpha)} 个",
    }


def format_multiple(res: dict) -> str:
    if not isinstance(res, dict) or res.get("error"):
        return f"多重比较校正失败：{(res or {}).get('error')}"
    parts = [f"p={p:.4g}→校正 {a:.4g}{'*' if r else ''}" for p, a, r in zip(res["pvals"], res["adjusted"], res["rejected"])]
    return f"多重比较校正（{res['method'].upper()}，m={res['m']}）：" + "；".join(parts) + "。" + res["conclusion"] + "（* 表示校正后显著）"


# ---------------------------------------------------------------------------- 非参数检验
def mann_whitney_u(a, b, alpha: float = 0.05) -> dict:
    """Mann–Whitney U 检验（正态近似 + 连续性校正 + 结校正）。"""
    x = np.asarray(a, dtype=float)
    y = np.asarray(b, dtype=float)
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return {"test": "mann_whitney", "error": "每组至少需要 2 个观测"}
    combined = np.concatenate([x, y])
    ranks = _stats._rankdata(combined)
    r1 = float(ranks[:n1].sum())
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    u = min(u1, u2)
    mu = n1 * n2 / 2.0
    n = n1 + n2
    _, counts = np.unique(combined, return_counts=True)
    tie = float(sum(c ** 3 - c for c in counts if c > 1))
    var = n1 * n2 / 12.0 * ((n + 1) - tie / (n * (n - 1))) if n > 1 else 0.0
    if var <= 0:
        return {"test": "mann_whitney", "error": "数据无变异，无法检验"}
    diff = u1 - mu
    cc = 0.5 * (1 if diff > 0 else -1) if diff != 0 else 0.0
    z = (diff - cc) / math.sqrt(var)
    p = 2.0 * (1.0 - _stats.norm_cdf(abs(z)))
    rb = 2.0 * u1 / (n1 * n2) - 1.0  # rank-biserial r
    sig = p < alpha
    return {
        "test": "mann_whitney", "n1": n1, "n2": n2, "U": float(u), "U1": float(u1), "z": z, "p": p,
        "p_text": _p_text(p), "rank_biserial": rb, "alpha": alpha,
        "median1": float(np.median(x)), "median2": float(np.median(y)),
        "conclusion": ("两组分布位置差异显著" if sig else "两组分布位置差异不显著") + f"（Mann–Whitney U={u:.4g}, z={z:.3f}, p={p:.4g}，rank-biserial r={rb:.3f}）",
    }


def wilcoxon_signed_rank(a, b, alpha: float = 0.05) -> dict:
    """Wilcoxon 符号秩检验（配对大样本正态近似）。"""
    x = np.asarray(a, dtype=float)
    y = np.asarray(b, dtype=float)
    if len(x) != len(y):
        return {"test": "wilcoxon", "error": "配对样本长度必须一致"}
    d = x - y
    d = d[d != 0]
    n = len(d)
    if n < 2:
        return {"test": "wilcoxon", "error": "非零差值不足 2 个"}
    ranks = _stats._rankdata(np.abs(d))
    w_plus = float(ranks[d > 0].sum())
    w_minus = float(ranks[d < 0].sum())
    w = min(w_plus, w_minus)
    mu = n * (n + 1) / 4.0
    _, counts = np.unique(np.abs(d), return_counts=True)
    tie = float(sum(c ** 3 - c for c in counts if c > 1))
    var = n * (n + 1) * (2 * n + 1) / 24.0 - tie / 48.0
    if var <= 0:
        return {"test": "wilcoxon", "error": "数据无变异，无法检验"}
    diff = w_plus - mu
    cc = 0.5 * (1 if diff > 0 else -1) if diff != 0 else 0.0
    z = (diff - cc) / math.sqrt(var)
    p = 2.0 * (1.0 - _stats.norm_cdf(abs(z)))
    r = abs(z) / math.sqrt(n)
    sig = p < alpha
    return {
        "test": "wilcoxon", "n": n, "W": w, "W_plus": w_plus, "W_minus": w_minus, "z": z, "p": p,
        "p_text": _p_text(p), "r": r, "median_diff": float(np.median(d)), "alpha": alpha,
        "conclusion": ("配对差异显著" if sig else "配对差异不显著") + f"（Wilcoxon W={w:.4g}, z={z:.3f}, p={p:.4g}, r={r:.3f}）",
    }


def kruskal_wallis(*groups, alpha: float = 0.05) -> dict:
    """Kruskal–Wallis 多组非参数检验（卡方近似 + 结校正）。"""
    arrs = [np.asarray(g, dtype=float) for g in groups if len(np.asarray(g)) > 0]
    k = len(arrs)
    if k < 2:
        return {"test": "kruskal", "error": "至少需要 2 组数据"}
    sizes = [len(g) for g in arrs]
    N = sum(sizes)
    if N <= k:
        return {"test": "kruskal", "error": "每组至少需要 1 个观测且总变异不足"}
    combined = np.concatenate(arrs)
    ranks = _stats._rankdata(combined)
    H = 0.0
    start = 0
    for g in arrs:
        s = float(ranks[start:start + len(g)].sum())
        H += s * s / len(g)
        start += len(g)
    H = 12.0 / (N * (N + 1)) * H - 3.0 * (N + 1)
    _, counts = np.unique(combined, return_counts=True)
    tie = float(sum(c ** 3 - c for c in counts if c > 1))
    corr = 1.0 - tie / (N ** 3 - N) if N > 1 else 1.0
    if corr > 0:
        H /= corr
    df = k - 1
    p = chi2_sf(max(H, 0.0), df)
    sig = p < alpha
    return {
        "test": "kruskal", "k": k, "n": N, "H": H, "df": df, "p": p, "p_text": _p_text(p), "alpha": alpha,
        "medians": [float(np.median(g)) for g in arrs],
        "conclusion": ("各组总体分布差异显著" if sig else "各组总体分布差异不显著") + f"（Kruskal–Wallis H({df})={H:.3f}, p={p:.4g}）",
    }


# ---------------------------------------------------------------------------- 蒙特卡洛功效模拟
def simulate_two_means(effect_size: float = 0.5, n_per_group: int = 64, alpha: float = 0.05,
                       n_sim: int = 1000, seed: int = 42) -> dict:
    """两独立样本（Welch t）蒙特卡洛功效模拟：在给定 d、每组样本量下估计检验功效与经验 α。"""
    n = int(n_per_group)
    if n < 3 or n_sim < 10:
        return {"test": "sim_power", "error": "n_per_group≥3 且 n_sim≥10"}
    d = float(effect_size)
    rng = np.random.default_rng(int(seed))
    hits = 0
    estimates = []
    df = 2.0 * (n - 1)
    for _ in range(int(n_sim)):
        a = rng.normal(d, 1.0, n)
        b = rng.normal(0.0, 1.0, n)
        m1, m2 = float(a.mean()), float(b.mean())
        v1, v2 = float(a.var(ddof=1)), float(b.var(ddof=1))
        se = math.sqrt(v1 / n + v2 / n)
        if se <= 0:
            continue
        tval = (m1 - m2) / se
        p = _stats.t_two_sided_p(tval, df)
        if p < alpha:
            hits += 1
        estimates.append(m1 - m2)
    sims = len(estimates)
    power = hits / sims if sims else 0.0
    mean_est = float(np.mean(estimates)) if estimates else 0.0
    if abs(d) < 1e-12:
        concl = f"零效应下的经验 I 类错误率={power:.3f}（理论 α={alpha}）"
        key = "type1_error"
    else:
        concl = f"d={d}、每组 n={n} 时检验功效={power:.3f}（目标 0.8）"
        key = "power"
    return {
        "test": "sim_power", "design": "two_means_welch", "effect_size": d, "n_per_group": n,
        "n_total": 2 * n, "alpha": alpha, "n_sim": sims, "power": power, "type1_error": power if abs(d) < 1e-12 else None,
        "mean_estimate": mean_est, "key_result": key, "conclusion": concl,
    }


def simulate_correlation(rho: float = 0.3, n: int = 100, alpha: float = 0.05,
                         n_sim: int = 1000, seed: int = 42) -> dict:
    """Pearson 相关的蒙特卡洛功效模拟。"""
    n = int(n)
    if n < 4 or n_sim < 10:
        return {"test": "sim_power", "error": "n≥4 且 n_sim≥10"}
    rng = np.random.default_rng(int(seed))
    r_val = float(rho)
    hits = 0
    rs = []
    for _ in range(int(n_sim)):
        x = rng.normal(0.0, 1.0, n)
        y = r_val * x + math.sqrt(max(0.0, 1.0 - r_val * r_val)) * rng.normal(0.0, 1.0, n)
        rr = float(np.corrcoef(x, y)[0, 1])
        if not math.isfinite(rr):
            continue
        rr = max(-0.999999, min(0.999999, rr))
        tval = rr * math.sqrt((n - 2) / (1.0 - rr * rr))
        p = _stats.t_two_sided_p(tval, n - 2)
        if p < alpha:
            hits += 1
        rs.append(rr)
    sims = len(rs)
    power = hits / sims if sims else 0.0
    key = "type1_error" if abs(r_val) < 1e-12 else "power"
    concl = (f"ρ=0 时经验 I 类错误率={power:.3f}" if key == "type1_error"
             else f"ρ={r_val}、n={n} 时检验功效={power:.3f}（目标 0.8）")
    return {
        "test": "sim_power", "design": "correlation", "rho": r_val, "n": n, "alpha": alpha,
        "n_sim": sims, "power": power, "type1_error": power if key == "type1_error" else None,
        "mean_r": float(np.mean(rs)) if rs else 0.0, "key_result": key, "conclusion": concl,
    }


def format_sim(res: dict) -> str:
    if not isinstance(res, dict) or res.get("error"):
        return f"模拟失败：{(res or {}).get('error')}"
    return f"蒙特卡洛功效模拟（{res.get('design')}，{res.get('n_sim')} 次重复，α={res.get('alpha')}）：{res['conclusion']}"