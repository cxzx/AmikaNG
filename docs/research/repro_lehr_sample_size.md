# T319 基线复现报告：Lehr(1992) 样本量快捷式

## 外部结论（被依赖的原文说法）
- Lehr 1992：两独立样本均值比较、双侧 α=0.05、power=0.80 → 每组 n ≈ 16/d²
- Cohen 1988 (2nd ed.) Table 2.4：d=0.5 → 每组 64 人

## 设置对照
| 项 | 原文 | 本机 |
|---|---|---|
| 公式 | n≈16/d²（快捷式）；精确正态近似 n=2(z₀.₉₇₅+z₀.₈₀)²/d² | `stats_core.sample_size_two_means`：n=2·((z_{1-α/2}+z_power)/d)² 上取整 |
| 检验 | 双侧两样本 t | Welch/合并 t（`t_two_sided_p`，不完全 Beta 连分式） |
| 依赖 | — | 纯 math+numpy，无 scipy |

## 结果（待脚本实际运行回填）
- 本机 n/组 = 63（静态推演），vs Lehr 64、Cohen 64 → 偏差 1 人
- Monte Carlo 实测功率：待运行 `python tests/test_repro_sample_size_lehr.py` 后回填
- 证伪条件①：满足（≤1 人）　②：待验证

## 偏差说明
Lehr 16/d² 是精确正态近似（62.79→63）向上凑整到 64 的快捷值；本机实现取 63 恰是精确式的上取整，属口径差异而非实现错误。

## 复跑方式
