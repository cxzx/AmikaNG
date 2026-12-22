"""Amika 自研视觉分类训练封装（纯 NumPy，1–6 维，显式反向）。

包含：
  * ``train_vision_classifier``：小批量交叉熵训练循环（AdamW + 梯度裁剪）；
  * ``evaluate_vision_classifier``：无梯度评估损失与准确率；
  * ``save_vision_classifier_checkpoint`` / ``load_vision_classifier_checkpoint``：
    保存结构配置、参数与元信息，可一键恢复并继续预测 / 训练。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

from . import nn
from .vision_backbone import VisionClassifierND


def _validate_batch(model: VisionClassifierND, batch: dict) -> Tuple[np.ndarray, np.ndarray]:
    if not isinstance(batch, dict):
        raise ValueError("每个 batch 必须是字典")
    if "x" not in batch or "labels" not in batch:
        raise ValueError("batch 必须包含 x 与 labels")
    x = np.asarray(batch["x"], dtype=np.float64)
    if x.ndim != model.ndim + 2 or x.shape[-1] != model.backbone.in_channels:
        raise ValueError(
            f"x 形状需为 (N, {model.ndim} 个空间维, {model.backbone.in_channels})，收到 {x.shape}")
    labels = np.asarray(batch["labels"], dtype=np.int64)
    if labels.ndim != 1 or labels.shape[0] != x.shape[0]:
        raise ValueError(f"labels 形状需为 ({x.shape[0]},)，收到 {labels.shape}")
    if x.shape[0] == 0:
        raise ValueError("batch 不能为空")
    if np.any(labels < 0) or np.any(labels >= model.num_classes):
        raise ValueError(f"labels 必须在 [0, {model.num_classes}) 范围内")
    return x, labels


def train_vision_classifier(model: VisionClassifierND, batches: Iterable[dict],
                            steps: Optional[int] = None, lr: float = 1e-3,
                            weight_decay: float = 0.01,
                            grad_clip: float = 1.0) -> Dict:
    """按小批量训练视觉分类器；返回每步损失记录。"""
    batch_list: List[dict] = list(batches)
    if not batch_list:
        raise ValueError("batches 不能为空")
    total_steps = len(batch_list) if steps is None else int(steps)
    if total_steps < 1:
        raise ValueError("steps 必须为正整数")
    prepared = [_validate_batch(model, b) for b in batch_list]
    opt = nn.AdamW(model, lr=lr, weight_decay=weight_decay)
    losses: List[float] = []
    for step in range(total_steps):
        x, labels = prepared[step % len(prepared)]
        opt.zero_grad()
        logits = model.forward(x)
        loss, dlogits = nn.softmax_cross_entropy(logits, labels)
        model.backward(dlogits)
        nn.clip_grad_norm([p for _, p in model.parameters()], grad_clip)
        opt.step()
        losses.append(float(loss))
    return {"losses": losses, "first_loss": losses[0], "last_loss": losses[-1],
            "steps": total_steps}


def evaluate_vision_classifier(model: VisionClassifierND,
                               batches: Iterable[dict]) -> Dict:
    """无参数更新的分类评估：返回样本加权损失与准确率。"""
    batch_list: List[dict] = list(batches)
    if not batch_list:
        raise ValueError("batches 不能为空")
    was_training = model.training
    model.eval()
    total_loss = 0.0
    total = 0
    correct = 0
    try:
        for batch in batch_list:
            x, labels = _validate_batch(model, batch)
            logits = model.forward(x)
            loss, _ = nn.softmax_cross_entropy(logits, labels)
            pred = np.argmax(logits, axis=-1)
            total_loss += float(loss) * labels.shape[0]
            total += labels.shape[0]
            correct += int(np.sum(pred == labels))
    finally:
        model.train(was_training)
    return {
        "loss": total_loss / max(1, total),
        "accuracy": correct / max(1, total),
        "samples": total,
        "batches": len(batch_list),
    }


def save_vision_classifier_checkpoint(path: str, model: VisionClassifierND,
                                      metadata: Optional[dict] = None) -> str:
    meta = {"format": "amika-vision-classifier-v1",
            "vision_classifier_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_vision_classifier_checkpoint(path: str, strict: bool = True
                                      ) -> Tuple[VisionClassifierND, Dict]:
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("vision_classifier_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 vision_classifier_config，无法恢复视觉分类器")
    model = VisionClassifierND(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


__all__ = [
    "train_vision_classifier", "evaluate_vision_classifier",
    "save_vision_classifier_checkpoint", "load_vision_classifier_checkpoint",
]