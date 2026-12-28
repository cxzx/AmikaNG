"""T319 基线复现：Lehr(1992) 样本量快捷式 vs 本机 stats_core 实现。

外部说法：
  - Lehr 1992: 两独立样本均值比较、双侧 α=0.05、power=0.80 → 每组 n ≈ 16/d²
  - Cohen 1988 (2nd ed.) Table 2.4: d=0.5 → 每组 64

复现设置：本机 stats_core.sample_size_two_means（正态近似精确式）；
验收（证伪条件，任一失败即复现失败）：
  ① 本机 n 与 Lehr 式/Cohen 表偏差 ≤1 人
  ② 用本机 n 做 2000 次 Monte Carlo 双样本合并方差 t 检验，实测功率 ∈ 0.80±0.03
可复跑：python tests/test_repro_sample_size_lehr.py
"""
import math
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from amika_ng.selfmodel.stats_core import sample_size_two_means, t_two_sided_p

D = 0.5
ALPHA = 0.05
POWER = 0.80
N_BOOT_MC = 2000
SEED = 20261226


def lehr_rule(d: float) -> int:
    return math.ceil(16.0 / (d * d))


def exact_normal(d: float, alpha: float, power: float) -> int:
    from amika_ng.selfmodel.stats_core import norm_ppf
    za = norm_ppf(1 - alpha / 2)
    zb = norm_ppf(power)
    return math.ceil(2.0 * ((za + zb) / d) ** 2)


def mc_power(n_per_group: float, d: float, alpha: float, seed: int, n_mc: int) -> float:
    """两组等方差、真效应 d 的 Monte Carlo 功率（合并方差 t 检验，双侧）。"""
    rng = np.random.default_rng(seed)
    sd = 1.0
    half = d / 2.0
    n1 = int(math.ceil(n_per_group))
    n2 = n_per_group - n1  # 63.0 时为 0；本机 n 为整数，直接取 n
    n1 = n2 = n1
    rejects = 0
    for _ in range(n_mc):
        x = rng.normal(half, sd, n1)
        y = rng.normal(-half, sd, n2)
        m1, m2 = x.mean(), y.mean()
        v1, v2 = x.var(ddof=1), y.var(ddof=1)
        sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
        t = (m1 - m2) / (sp * math.sqrt(1.0 / n1 + 1.0 / n2))
        df = n1 + n2 - 2
        if t_two_sided_p(t, df) < alpha:
            rejects += 1
    return rejects / n_mc


def main() -> int:
    res = sample_size_two_means(D, alpha=ALPHA, power=POWER)
    assert "error" not in res, res
    n_local = res["n_per_group"]
    n_lehr = lehr_rule(D)
    n_exact = exact_normal(D, ALPHA, POWER)

    print(f"[原文设置] Lehr 16/d²       → n/组 = {n_lehr}")
    print(f"[原文参照] Cohen Table 2.4  → n/组 = 64 (d=0.5)")
    print(f"[精确正态] 2(z_{1-α/2}+z_β)²/d² → n/组 = {n_exact}")
    print(f"[本机实现] stats_core       → n/组 = {n_local}  (公式: {res['formula']})")

    dev_lehr = abs(n_local - n_lehr)
    dev_cohen = abs(n_local - 64)
    cond1 = dev_lehr <= 1 and dev_cohen <= 1
    print(f"[偏差] vs Lehr={dev_lehr}, vs Cohen={dev_cohen} → 条件① {'通过' if cond1 else '失败'}")

    pwr = mc_power(n_local, D, ALPHA, SEED, N_BOOT_MC)
    cond2 = abs(pwr - POWER) <= 0.03
    print(f"[Monte Carlo] n={n_local}/组, {N_BOOT_MC} 次重复, seed={SEED} → 实测功率={pwr:.4f} "
          f"→ 条件② {'通过' if cond2 else '失败'}")

    ok = cond1 and cond2
    print(f"\n[结论] 复现{'成功' if ok else '失败'}：本机实现与外部结论"
          f"{'一致（偏差 ≤1 人，功率 0.80±0.03 内）' if ok else '存在偏差，需核查实现'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
