"""选择性突触抑制（SSD）式机器遗忘研究工具（clean-room 自研，默认不自动启用）。

思想来源（只借鉴公开概念，不复制第三方源码）：
  https://www.kaggle.com/code/luispintoc/selective-synaptic-dampening-ssd

实现要点：
- 用 |weight| * fisher（参数重要性）识别与遗忘目标相关的权重；
- 只对超过阈值的权重按其重要性比例做有界抑制，保护掩码内的权重保持不变；
- 输出新参数字典，不原地修改，并返回抑制比例/变化量等审计统计。
本模块仅作为研究/离线实验工具，不接入自动训练或线上推理；任何真实遗忘效果
必须在独立遗忘集与保留集上评测，不能用参数量变化冒充能力结论。
"""
from __future__ import annotations

from typing import Any, Optional

import numpy as np


def _validate(params: dict[str, np.ndarray], other: dict[str, np.ndarray], name: str) -> None:
    if not isinstance(params, dict) or not params:
        raise ValueError("params 必须是非空字典")
    for key, value in params.items():
        if key not in other:
            raise ValueError(f"{name} 缺少参数 {key}")
        a = np.asarray(value, dtype=np.float64)
        b = np.asarray(other[key], dtype=np.float64)
        if a.shape != b.shape:
            raise ValueError(f"{key} 形状不一致: {a.shape} vs {b.shape}")
        if not np.all(np.isfinite(a)) or not np.all(np.isfinite(b)):
            raise ValueError(f"{key} 包含 NaN/Inf")


def estimate_fisher(params: dict[str, np.ndarray],
                    gradients: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """用梯度平方的均值近似每个参数张量的 Fisher 重要性（仅支持同形状输入）。"""
    _validate(params, gradients, "gradients")
    return {k: np.square(np.asarray(gradients[k], dtype=np.float64)) for k in params}


def selective_synaptic_dampening(
    params: dict[str, np.ndarray],
    fisher: Optional[dict[str, np.ndarray]] = None,
    *,
    forget_mask: Optional[dict[str, np.ndarray]] = None,
    protect_mask: Optional[dict[str, np.ndarray]] = None,
    threshold: float = 0.5,
    max_damp: float = 0.9,
) -> dict[str, Any]:
    """对高重要性遗忘相关权重做选择性抑制，返回新参数与审计统计。

    score_t = |w_t| * fisher_t，按张量内最大值归一化到 [0,1]；
    mask_t 为 forget_mask（默认全 1）且去掉 protect_mask；
    超过 threshold 的部分线性映射到 [0, max_damp] 的抑制比例。
    """
    if not 0.0 <= float(threshold) < 1.0:
        raise ValueError("threshold 必须在 [0,1) 内")
    if not 0.0 <= float(max_damp) <= 1.0:
        raise ValueError("max_damp 必须在 [0,1] 内")
    if not isinstance(params, dict) or not params:
        raise ValueError("params 必须是非空字典")
    if fisher is not None:
        _validate(params, fisher, "fisher")
    if forget_mask is not None:
        _validate(params, forget_mask, "forget_mask")
    if protect_mask is not None:
        _validate(params, protect_mask, "protect_mask")

    out: dict[str, np.ndarray] = {}
    total_weights = 0
    changed = 0
    total_abs_delta = 0.0
    for key, raw_w in params.items():
        w = np.asarray(raw_w, dtype=np.float64)
        f = np.ones_like(w) if fisher is None else np.asarray(fisher[key], dtype=np.float64)
        importance = np.abs(w) * f
        denom = float(np.max(importance)) if importance.size else 0.0
        score = importance / denom if denom > 0 else np.zeros_like(importance)
        mask = np.ones_like(score) if forget_mask is None else np.asarray(forget_mask[key], dtype=np.float64)
        if protect_mask is not None:
            mask = mask * (1.0 - np.clip(np.asarray(protect_mask[key], dtype=np.float64), 0.0, 1.0))
        mask = np.clip(mask, 0.0, 1.0)
        effective = score * mask
        damp = np.clip((effective - float(threshold)) / (1.0 - float(threshold)), 0.0, 1.0) * float(max_damp)
        new_w = w * (1.0 - damp)
        out[key] = new_w.astype(np.asarray(raw_w).dtype, copy=False)
        total_weights += int(w.size)
        changed += int(np.count_nonzero(damp > 0))
        total_abs_delta += float(np.sum(np.abs(new_w - w)))
    return {
        "params": out,
        "stats": {
            "total_weights": total_weights,
            "damped_weights": changed,
            "damped_fraction": round(changed / max(1, total_weights), 6),
            "total_abs_delta": round(total_abs_delta, 8),
            "threshold": float(threshold),
            "max_damp": float(max_damp),
            "note": "research-only SSD utility；未在独立遗忘/保留评测前不宣称遗忘成功。",
        },
    }


def unlearning_score(forget_before: float, forget_after: float,
                     retain_before: float, retain_after: float) -> dict[str, float]:
    """简单的遗忘/保留汇总：遗忘分数越低越好，保留分数越高越好（仅用于报告）。"""
    return {
        "forget_delta": float(forget_before - forget_after),
        "retain_delta": float(retain_after - retain_before),
        "forget_drop_ratio": float((forget_before - forget_after) / max(1e-9, abs(forget_before))),
        "retain_keep_ratio": float(1.0 - (retain_before - retain_after) / max(1e-9, abs(retain_before))),
    }


__all__ = ["estimate_fisher", "selective_synaptic_dampening", "unlearning_score"]