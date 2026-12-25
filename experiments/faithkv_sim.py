#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""任务 T375（降级复现）：《FaithKV: Diagnosing and Mitigating Faithfulness
Collapse in Heterogeneous KV-Cache Collaboration》arXiv 2612.28330。

原文不可达（fetch 被拒），论文实验表/基线/复现命令均未核实，
以下为按标题语义反推的纯 NumPy 模拟，证据等级 C，全部数字自产。

模拟设定：
- 主模型与若干 donor 模型各有 d 维表示空间；
- 异构性 = donor 空间相对主模型做随机正交旋转（角度 theta 刻画错配强度）；
- KV 借入后主任务 faithfulness 用借入表示对主任务方向的保真度衡量；
- 对比三种策略：naive 借入 / 按相似度选 donor / 相似度选 donor + 低秩重投影。

运行：python experiments/faithkv_sim.py
"""
import numpy as np

rng = np.random.default_rng(42)
D = 64          # 表示维度
RANK = 16       # 低秩重投影秩
N_DONORS = 5
N_QUERY = 32
REPS = 8


def rot(theta: float, d: int) -> np.ndarray:
    """在随机二维平面内旋转 theta，其余维度恒等 —— 错配强度可控的正交矩阵。"""
    Q = np.eye(d)
    i, j = rng.choice(d, 2, replace=False)
    c, s = np.cos(theta), np.sin(theta)
    Q[i, i], Q[i, j] = c, -s
    Q[j, i], Q[j, j] = s, c
    return Q


def faithfulness(borrowed: np.ndarray, task_dirs: np.ndarray) -> float:
    """借入 KV 在主任务方向上的平均能量占比（1=完全忠实）。"""
    proj = borrowed @ task_dirs
    num = (proj ** 2).sum(axis=1)
    den = (borrowed ** 2).sum(axis=1)
    return float((num / den).mean())


def run(theta: float, strategy: str) -> float:
    scores = []
    for _ in range(REPS):
        # 主任务方向：正交化的随机子空间
        task = np.linalg.qr(rng.standard_normal((D, RANK)))[0]
        donors = [rot(theta, D) for _ in range(N_DONORS)]
        donor_kvs = [rng.standard_normal((N_QUERY, D)) for _ in donors]

        if strategy == "naive":
            kv = donor_kvs[0]
        else:
            # 按 donor KV 与任务子空间的相似度选 donor
            sims = [faithfulness(kv, task) for kv in donor_kvs]
            kv = donor_kvs[int(np.argmax(sims))]

        if strategy == "reproject":
            # 低秩重投影：先变换回主空间语义（最小二乘拟合到任务子空间附近）
            # 用 SVD 取主方向，把借入 KV 重投到任务子空间的扩展空间
            cov = kv.T @ kv
            U, S, _ = np.linalg.svd(cov)
            W = U[:, :RANK]                      # donor 侧主方向
            # 学一个线性映射把 donor 主方向对齐到任务子空间（LS 最小二乘）
            M = np.linalg.lstsq(W, task, rcond=None)[0]  # (RANK x RANK)
            kv = kv @ W @ M @ task               # 落回任务子空间的表示

        scores.append(faithfulness(kv, task))
    return float(np.mean(scores))


def main():
    print(f"{'theta(rad)':>10} | {'naive':>8} | {'sim-select':>10} | {'select+reproj':>14}")
    print("-" * 52)
    for theta in [0.0, 0.15, 0.3, 0.6, 1.0, 1.5]:
        a = run(theta, "naive")
        b = run(theta, "select")
        c = run(theta, "reproject")
        print(f"{theta:>10.2f} | {a:>8.3f} | {b:>10.3f} | {c:>14.3f}")


if __name__ == "__main__":
    main()
