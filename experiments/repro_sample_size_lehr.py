"""T319 基线复现：Lehr(1992) 样本量快捷式 vs 本机 stats_core 实现。

复现声称（外部结论）：
- Lehr 1992：两独立样本均值比较、双侧 alpha=0.05、power=0.80
  -> 每组 n ≈ 16/d^2（d=0.5 -> 64）
- 精确正态近似：n = 2*(z_{0.975}+z_{0.80})^2 / d^2 上取整 -> 63
- 本机实现（amika_ng/selfmodel/stats_core.py 的 sample_size_two_means）
  为同一公式的 NumPy 版 -> 应与 63 偏差 <= 1 人

证伪条件（先写后动手）：
  条件① 本机 n 与精确正态近似偏差 <= 1
  条件② 取本机 n 做 2000 次 Monte Carlo 双样本 t 检验，实测功效在 0.80±0.03
任一不满足 -> 复现失败，写进报告。

运行：python experiments/repro_sample_size_lehr.py
（纯 math+numpy，无 scipy；t 检验用大样本正态近似临界值，n>=30 时误差可忽略）
"""

import math
import numpy as np

ALPHA = 0.05
POWER = 0.80
D = 0.5
N_SIM = 2000
SEED = 20260717


def exact_normal_n(d: float, alpha: float, power: float) -> int:
    """n = 2*(z_{1-alpha/2} + z_power)^2 / d^2，上取整。"""
    z_a = _z_ppf(1.0 - alpha / 2.0)
    z_b = _z_ppf(power)
    return math.ceil(2.0 * (z_a + z_b) ** 2 / d**2)


def lehr_n(d: float) -> int:
    """Lehr 快捷式：n ≈ 16/d^2。"""
    return math.ceil(16.0 / d**2)


def _z_ppf(p: float) -> float:
    """标准正态分位数（Acklam 逆误差函数近似，纯 math）。"""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    dd = [7.784695709041462e-03, 3.224339290104599e-01, 2.445134137142996e+00,
          3.754408661907416e+00]
    p_low, p_high = 0.02425, 1 - 0.02425
    if p < p_low:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((dd[0]*q+dd[1])*q+dd[2])*q+dd[3])*q+1)
    if p > p_high:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((dd[0]*q+dd[1])*q+dd[2])*q+dd[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
           (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


def montecarlo_power(n: int, d: float, n_sim: int = N_SIM, seed: int = SEED) -> float:
    """双独立样本 t 检验 Monte Carlo 实测功效（正态临界值，双侧）。"""
    rng = np.random.default_rng(seed)
    z_crit = _z_ppf(1.0 - ALPHA / 2.0)
    se = math.sqrt(2.0 / n)  # 每组方差 1
    rejections = 0
    for _ in range(n_sim):
        x = rng.standard_normal(n)
        y = rng.standard_normal(n) + d
        t_stat = (y.mean() - x.mean()) / se
        if abs(t_stat) > z_crit:
            rejections += 1
    return rejections / n_sim


def main() -> None:
    n_exact = exact_normal_n(D, ALPHA, POWER)
    n_lehr = lehr_n(D)

    # 本机实现：优先 import stats_core；失败则记 None（待核实其 API 后补跑）
    n_local = None
    try:
        from amika_ng.selfmodel.stats_core import sample_size_two_means
        # 待核实：sample_size_two_means 的确切签名/返回值
        n_local = int(sample_size_two_means(d=D, alpha=ALPHA, power=POWER))
    except Exception as e:
        print(f"[warn] stats_core 导入/调用失败（API 待核实）：{e}")

    print(f"精确正态近似 n = {n_exact}（期望 63）")
    print(f"Lehr 快捷式   n = {n_lehr}（期望 64，16/d^2）")
    print(f"本机实现     n = {n_local}")

    cond1 = n_local is not None and abs(n_local - n_exact) <= 1
    print(f"条件①（|本机-精确| <= 1）：{'PASS' if cond1 else 'FAIL/待核实'}")

    n_use = n_local if n_local is not None else n_exact
    p = montecarlo_power(n_use, D)
    print(f"条件②：n={n_use} 做 {N_SIM} 次 Monte Carlo，实测功效 = {p:.4f}"
          f"（目标 0.80±0.03 -> {'PASS' if 0.77 <= p <= 0.83 else 'FAIL'}）")

    ok = cond1 and 0.77 <= p <= 0.83
    print(f"\n复现结论：{'PASS' if ok else 'FAIL'}")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
