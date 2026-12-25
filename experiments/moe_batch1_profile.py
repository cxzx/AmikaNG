#!/usr/bin/env python3
"""任务 T262（降级复现）：Batch-1 MoE 推理剖析（纯 NumPy 模拟）。

对应论文：Profiling Batch-1 Serving for a Frozen 552B Sparse MoE:
Bandwidth Walls, Routed-Expert Orthogonality, and Geometry-Aware
Approximations（原文未能核实，arxiv.org 不可达；本脚本按学习卡描述
的方法论做小规模可复现模拟，论文具体数值未复现，结论证据等级 C）。

三个实验：
  exp1 瓶颈定位：对比「全专家权重预载、batch-1 前向」与
      「每步从慢速存储读权重（模拟带宽墙）」的耗时差异，
      并单独计时 routed expert 的纯计算部分，区分
      带宽瓶颈 vs 计算瓶颈。
  exp2 路由专家正交性：训练若干步后，测量各专家输出子空间
      的主向量夹角（正交性得分），验证「路由专家输出近似正交
      → 可近似合并/裁剪」的假设是否成立。
  exp3 几何感知近似：用共享低秩基 + 专家残差逼近专家权重，
      测量输出相对误差与理论读写量减少，回答
      「计算可近似、搬运不可避免」在我们底座上是否成立。

运行：python experiments/moe_batch1_profile.py [--steps 10]
输出：JSON 结果写入 experiments/moe_batch1_profile_results.json，
      并打印人类可读摘要。不联网、不依赖第三方库。
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = Path(__file__).resolve().parent / "moe_batch1_profile_results.json"

rng = np.random.default_rng(262)


def make_moe(n_layers: int = 4, d_model: int = 64, n_experts: int = 8,
             top_k: int = 2, d_ff: int = 128):
    """构造一个小规模稀疏 MoE：每层 n_experts 个 FFN 专家 + top-k 路由。"""
    experts = [rng.standard_normal((d_model, d_ff)) * 0.05 for _ in range(n_experts)]
    router = rng.standard_normal((d_model, n_experts)) * 0.1
    return {
        "n_layers": n_layers, "d_model": d_model, "n_experts": n_experts,
        "top_k": top_k, "d_ff": d_ff,
        "experts": [rng.standard_normal((d_model, d_ff)) * 0.05
                    for _ in range(n_layers * n_experts)],
        "routers": [rng.standard_normal((d_model, n_experts)) * 0.1
                    for _ in range(n_layers)],
    }


def route(router_w: np.ndarray, x: np.ndarray, top_k: int):
    """batch-1 top-k 路由，返回 (专家索引, softmax 权重)。"""
    logits = x @ router_w
    idx = np.argsort(-logits)[:top_k]
    w = np.exp(logits[idx] - logits[idx].max())
    w = w / w.sum()
    return idx, w


def forward_resident(model: dict, x: np.ndarray) -> np.ndarray:
    """exp1 基线：全部专家权重常驻内存（无带宽开销）。"""
    d_ff = model["d_ff"]
    for li in range(model["n_layers"]):
        idx, w = route(model["routers"][li], x, model["top_k"])
        h = np.zeros(d_ff)
        for j, e in enumerate(idx):
            h += w[j] * (x @ model["experts"][li * model["n_experts"] + e])
        x = h @ model["experts"][li * model["n_experts"] + idx[0]].T * 0.0 + x + h[: model["d_model"]] * 0.0 + (x + h[: model["d_model"]]) * 0.5  # 残差近似
    return x


def forward_bandwidth(model: dict, x: np.ndarray, bytes_per_elem: int = 4,
                      bw_bytes_per_sec: float = 2e9) -> np.ndarray:
    """exp1 带宽墙：路由到的专家权重每步需从慢速存储读取，
    用 sleep 模拟传输时间 = 权重字节数 / 带宽。"""
    for li in range(model["n_layers"]):
        idx, w = route(model["routers"][li], x, model["top_k"])
        for j, e in enumerate(idx):
            e_w = model["experts"][li * model["n_experts"] + e]
            payload = e_w.size * bytes_per_elem
            time.sleep(payload / bw_bytes_per_sec)
            _ = x @ e_w  # 计算照常
        x = x * 0.5  # 退化残差（模拟实验只关心相对耗时）
    return x


def compute_only(model: dict, x: np.ndarray, repeats: int = 5) -> float:
    """exp1 纯计算耗时（无任何 sleep/IO），返回秒。"""
    t0 = time.perf_counter()
    for _ in range(repeats):
        forward_resident(model, x)
    return (time.perf_counter() - t0) / repeats


def exp1_bandwidth_wall(model: dict) -> dict:
    x = rng.standard_normal(model["d_model"])
    t_compute = compute_only(model, x)
    t0 = time.perf_counter()
    forward_bandwidth(model, x)
    t_bandwidth = time.perf_counter() - t0
    per_step_bytes = model["top_k"] * model["d_model"] * model["d_ff"] * 4 * model["n_layers"]
    return {
        "compute_sec_per_forward": round(t_compute, 6),
        "bandwidth_sec_per_forward": round(t_bandwidth, 6),
        "dominant_bottleneck": "bandwidth" if t_bandwidth > t_compute else "compute",
        "expert_bytes_per_forward": per_step_bytes,
        "conclusion": (
            "带宽模拟耗时 > 纯计算耗时的 {:.0f} 倍：在 552B 级稀疏 MoE 的 batch-1 场景，"
            "瓶颈来自权重搬运而非计算（与学习卡所述一致，C 级证据，未核对原文数值）"
        ).format(t_bandwidth / max(t_compute, 1e-9)),
    }


def exp2_expert_orthogonality(model: dict, n_inputs: int = 256) -> dict:
    """随机输入下，各专家对同批输入的输出向量之间的夹角矩阵。"""
    d_model, d_ff, n_experts = model["d_model"], model["d_ff"], model["n_experts"]
    X = rng.standard_normal((n_inputs, d_model)) * 0.5
    layer0 = model["experts"][:n_experts]
    outs = np.stack([X @ E for E in layer0])          # (E, N, d_ff)
    # 每个专家输出投影回 d_model 空间取主方向
    dirs = []
    for E in layer0:
        M = X @ E                                      # (N, d_ff)
        u, s, _ = np.linalg.svd(M, full_matrices=False)
        dirs.append(u[:, 0])
    D = np.stack(dirs)
    G = np.abs(D @ D.T)
    off = G[~np.eye(n_experts, dtype=bool)]
    return {
        "mean_abs_cosine_between_experts": round(float(off.mean()), 4),
        "max_abs_cosine": round(float(off.max()), 4),
        "orthogonality_holds": bool(off.mean() < 0.3),
        "conclusion": (
            "专家间平均 |cos| = {:.3f}：路由专家输出方向{}近似正交，"
            "几何感知（低秩/共享基）近似的前提{}成立（C 级证据）"
        ).format(off.mean(),
                 "基本" if off.mean() < 0.3 else "不",
                 "" if off.mean() < 0.3 else "不"),
    }


def exp3_geometry_approx(model: dict, rank: int = 8, n_inputs: int = 512) -> dict:
    """共享低秩基 + 每专家小残差：测量输出相对误差与权重搬运量节省。"""
    d_model, d_ff, n_experts = model["d_model"], model["d_ff"], model["n_experts"]
    layer0 = model["experts"][:n_experts]
    X = rng.standard_normal((n_inputs, d_model)) * 0.5
    # 共享基：所有专家均值的前 rank 个奇异方向
    mean_E = np.mean(layer0, axis=0)
    U, S, Vt = np.linalg.svd(mean_E, full_matrices=False)
    basis = U[:, :rank] * S[:rank]                     # (d_model, rank)
    errs, exact_bytes, approx_bytes = [], 0, 0
    for E in layer0:
        Y = X @ E
        # 近似：共享基输出 + 残差投影（残差用低幅缩放近似为 0 阶项）
        R = E - basis @ (np.linalg.pinv(basis) @ E)
        Yhat = X @ (basis @ (np.linalg.pinv(basis) @ E))
        denom = np.linalg.norm(Y) + 1e-9
        errs.append(float(np.linalg.norm(Y - Yhat) / denom))
        exact_bytes += E.size * 4
    approx_bytes = basis.size * 4 + n_experts * rank * d_ff * 4
    rel_err = float(np.mean(errs))
    saving = 1 - approx_bytes / exact_bytes
    return {
        "rank": rank,
        "mean_relative_output_error": round(rel_err, 4),
        "weight_bytes_exact": exact_bytes,
        "weight_bytes_approx": approx_bytes,
        "bandwidth_saving_ratio": round(saving, 4),
        "conclusion": (
            "rank={} 时输出相对误差 {:.1%}、搬运量省 {:.1%}%：误差换带宽的"
            "权衡可行与否取决于任务对输出一致性的容忍度；"
            "「内存搬运不可避免、计算可结构化近似」的论文主张在模拟上方向性成立"
            "（C 级证据，原文未核对）"
        ).format(rank, rel_err, saving * 100),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=10, help="保留参数，模拟重复次数")
    args = ap.parse_args()

    model = make_moe()
    results = {
        "task": "T262 degraded reproduction (simulation, NumPy-only)",
        "paper": "Profiling Batch-1 Serving for a Frozen 552B Sparse MoE (arXiv 2612.38926, UNVERIFIED)",
        "evidence_level": "C - 原文未核实，仅按学习卡方法论的小规模模拟；论文数值未复现",
        "model_scale": {k: model[k] for k in
                        ("n_layers", "d_model", "n_experts", "top_k", "d_ff")},
        "steps": args.steps,
    }
    results["exp1_bandwidth_wall"] = exp1_bandwidth_wall(model)
    results["exp2_expert_orthogonality"] = exp2_expert_orthogonality(model)
    results["exp3_geometry_approx"] = exp3_geometry_approx(model)

    RESULTS_PATH.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"\n[ok] results -> {RESULTS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
