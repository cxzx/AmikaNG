"""Amika 自研多模态训练 / 评估 / 生成统一封装（纯 NumPy 主核心）。

目标是把 ``MultimodalTransformerLM`` 的显式反向、文本位置交叉熵、
梯度裁剪、优化器、评测与条件生成串成可复用的生产级小批量循环。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional

import numpy as np

from . import nn
from .multimodal_core import MultimodalTransformerLM


def _batch_inputs(batch: dict) -> dict:
    if not isinstance(batch, dict):
        raise ValueError("每个 batch 必须是字典")
    if "text_ids" not in batch or "targets" not in batch:
        raise ValueError("batch 必须包含 text_ids 与 targets")
    keys = ("text_ids", "targets", "image", "audio", "image_tokens", "audio_tokens")
    return {k: batch[k] for k in keys if k in batch and batch[k] is not None}


def _forward_loss(model: MultimodalTransformerLM, batch: dict):
    items = _batch_inputs(batch)
    inputs = {k: v for k, v in items.items() if k != "targets"}
    logits = model.forward(**inputs)
    loss, dlogits = model.text_loss(logits, np.asarray(items["targets"], dtype=np.int64))
    return float(loss), dlogits, logits, items["targets"]


def train_multimodal(model: MultimodalTransformerLM, batches: Iterable[dict],
                     steps: Optional[int] = None, lr: float = 1e-3,
                     weight_decay: float = 0.01,
                     grad_clip: float = 1.0) -> Dict:
    """按小批量训练多模态语言模型；仅文本位置参与损失，图像/音频编码器一同反向。"""
    batch_list: List[dict] = list(batches)
    if not batch_list:
        raise ValueError("batches 不能为空")
    total_steps = len(batch_list) if steps is None else int(steps)
    if total_steps < 1:
        raise ValueError("steps 必须为正整数")
    opt = nn.AdamW(model, lr=lr, weight_decay=weight_decay)
    losses: List[float] = []
    for step in range(total_steps):
        batch = batch_list[step % len(batch_list)]
        opt.zero_grad()
        loss, dlogits, _, _ = _forward_loss(model, batch)
        model.backward(dlogits)
        nn.clip_grad_norm([p for _, p in model.parameters()], grad_clip)
        opt.step()
        losses.append(float(loss))
    return {"losses": losses, "first_loss": losses[0], "last_loss": losses[-1],
            "steps": total_steps}


def evaluate_multimodal(model: MultimodalTransformerLM, batches: Iterable[dict]) -> Dict:
    """无梯度更新地评估多模态模型：返回加权交叉熵与文本 token 准确率。"""
    batch_list: List[dict] = list(batches)
    if not batch_list:
        raise ValueError("batches 不能为空")
    was_training = model.training
    model.eval()
    total_loss = 0.0
    total_tokens = 0
    correct = 0
    try:
        for batch in batch_list:
            items = _batch_inputs(batch)
            inputs = {k: v for k, v in items.items() if k != "targets"}
            logits = model.forward(**inputs)
            targets = np.asarray(items["targets"], dtype=np.int64)
            loss, _ = model.text_loss(logits, targets)
            text_logits = model.text_logits(logits)
            if targets.ndim == 1:
                targets2 = targets[None, :]
            else:
                targets2 = targets
            n_tokens = int(targets2.size)
            total_loss += float(loss) * n_tokens
            total_tokens += n_tokens
            pred = np.argmax(text_logits, axis=-1)
            correct += int(np.sum(pred == targets2))
    finally:
        model.train(was_training)
    mean_loss = total_loss / max(1, total_tokens)
    return {
        "loss": mean_loss,
        "token_accuracy": correct / max(1, total_tokens),
        "tokens": total_tokens,
        "batches": len(batch_list),
    }


def generate_multimodal(model: MultimodalTransformerLM, prompt_ids: np.ndarray,
                        image: Optional[np.ndarray] = None,
                        audio: Optional[np.ndarray] = None,
                        max_new_tokens: int = 16, temperature: float = 1.0,
                        top_k: Optional[int] = None,
                        rng: Optional[np.random.Generator] = None) -> np.ndarray:
    """条件文本生成便捷入口（图像/音频可任选其一或同时提供）。"""
    return model.generate_text(prompt_ids, image=image, audio=audio,
                               max_new_tokens=max_new_tokens,
                               temperature=temperature, top_k=top_k, rng=rng)


__all__ = [
    "train_multimodal", "evaluate_multimodal", "generate_multimodal",
]