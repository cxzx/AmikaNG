"""混合后端训练封装：梯度累积、验证评估、早停、最佳检查点与后端迁移。

建立在 ``hybrid.HybridEngine`` 之上，默认走 NumPy 主核心；torch_compat / jax_compat
继承同一接口，因此同一套训练循环可以在三者间切换。训练批次可以直接来自
``training_data.iter_text_batches``。
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .hybrid import HybridEngine
from . import training_data as td


def make_text_batches(pairs=None, *, tokenizer=None, batch_size: int = 8,
                      max_seq: int = 160, shuffle: bool = False, seed: int = 0,
                      store_dir=None) -> List[Tuple[np.ndarray, np.ndarray]]:
    """把文本问答对编码成混合训练可用的 ``[(input_ids, targets), ...]`` 列表。"""
    return list(td.iter_text_batches(
        pairs, tokenizer=tokenizer, batch_size=batch_size, max_seq=max_seq,
        shuffle=shuffle, seed=seed, store_dir=store_dir,
    ))


def split_text_pairs(pairs: Sequence[Tuple[str, str]], val_ratio: float = 0.1,
                     seed: int = 0) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """确定性切分训练/验证问答对，供文本训练直接使用。"""
    items = list(pairs)
    if len(items) < 2:
        raise ValueError("至少需要 2 条问答对才能切分训练/验证集")
    ratio = float(val_ratio)
    if not 0.0 < ratio < 1.0:
        raise ValueError("val_ratio 必须在 (0, 1) 内")
    order = np.random.default_rng(int(seed)).permutation(len(items))
    n_val = max(1, min(len(items) - 1, int(round(len(items) * ratio))))
    val_idx = set(int(i) for i in order[:n_val])
    train = [items[i] for i in range(len(items)) if i not in val_idx]
    val = [items[i] for i in range(len(items)) if i in val_idx]
    return train, val


class HybridTrainer:
    """混合后端训练循环：微批梯度累积 + 评估/早停 + 最佳检查点恢复。"""

    def __init__(self, engine: HybridEngine,
                 train_batches: Iterable[Tuple[np.ndarray, np.ndarray]],
                 eval_batches: Optional[Iterable[Tuple[np.ndarray, np.ndarray]]] = None,
                 *, grad_accum_steps: int = 1, grad_clip: float = 1.0,
                 checkpoint_path: Optional[str] = None, restore: bool = False,
                 early_stopping_patience: int = 0, shuffle: bool = False,
                 restore_best: bool = False, seed: int = 0) -> None:
        if int(grad_accum_steps) < 1:
            raise ValueError("grad_accum_steps 必须 >= 1")
        if int(early_stopping_patience) < 0:
            raise ValueError("early_stopping_patience 必须 >= 0")
        self.engine = engine
        self.train_batches = list(train_batches)
        self.eval_batches = list(eval_batches) if eval_batches is not None else None
        if not self.train_batches:
            raise ValueError("train_batches 不能为空")
        if self.eval_batches is not None and not self.eval_batches:
            self.eval_batches = None
        for name, batches in (("train", self.train_batches), ("eval", self.eval_batches or [])):
            for ids, tgt in batches:
                if np.asarray(ids).shape != np.asarray(tgt).shape or np.asarray(ids).ndim != 2:
                    raise ValueError(f"{name} 批次 input_ids/targets 必须是同形状二维数组")
        self.grad_accum_steps = int(grad_accum_steps)
        self.grad_clip = float(grad_clip)
        self.checkpoint_path = str(checkpoint_path) if checkpoint_path else None
        self.restore = bool(restore)
        self.early_stopping_patience = int(early_stopping_patience)
        self.shuffle = bool(shuffle)
        self.restore_best = bool(restore_best)
        self.seed = int(seed)

    def _iter_epoch_batches(self, epoch: int) -> List[Tuple[np.ndarray, np.ndarray]]:
        batches = list(self.train_batches)
        if self.shuffle:
            order = np.random.default_rng(self.seed + epoch).permutation(len(batches))
            batches = [batches[int(i)] for i in order]
        return batches

    def train(self, epochs: int = 1) -> Dict[str, object]:
        epochs = int(epochs)
        if epochs < 1:
            raise ValueError("epochs 必须 >= 1")
        if self.restore and self.checkpoint_path and Path(self.checkpoint_path).is_file():
            self.engine.load(self.checkpoint_path)
        epoch_logs: List[dict] = []
        step_logs: List[dict] = []
        best_loss = float("inf")
        best_epoch = 0
        best_state = None
        stale = 0
        stopped_early = False
        last_eval = None
        for epoch in range(1, epochs + 1):
            batches = self._iter_epoch_batches(epoch)
            epoch_losses: List[float] = []
            for start in range(0, len(batches), self.grad_accum_steps):
                group = batches[start:start + self.grad_accum_steps]
                losses: List[float] = []
                for ids, targets in group:
                    loss = self.engine.backward_step(ids, targets)
                    if not np.isfinite(loss):
                        raise FloatingPointError(f"第 {epoch} 轮出现非有限损失: {loss}")
                    losses.append(float(loss))
                info = self.engine.apply_gradients(grad_clip=self.grad_clip, divisor=len(group))
                mean_loss = float(sum(losses) / len(losses))
                epoch_losses.append(mean_loss)
                step_logs.append({
                    "epoch": epoch, "step": int(self.engine.step), "loss": mean_loss,
                    "microbatches": len(group), "grad_norm": float(info["grad_norm"]),
                    "lr": float(info["lr"]),
                })
            train_loss = float(sum(epoch_losses) / max(1, len(epoch_losses)))
            entry = {"epoch": epoch, "steps": int(self.engine.step), "train_loss": train_loss}
            if self.eval_batches is not None:
                ev = self.engine.evaluate(self.eval_batches)
                last_eval = float(ev["loss"])
                entry["eval_loss"] = last_eval
                metric = last_eval
            else:
                metric = train_loss
            improved = metric < best_loss - 1e-12
            if improved:
                best_loss, best_epoch, stale = metric, epoch, 0
                best_state = {k: np.asarray(v).copy() for k, v in self.engine.impl.state_dict().items()}
                if self.checkpoint_path:
                    self.engine.save(self.checkpoint_path, extra={
                        "best_epoch": epoch, "best_eval_loss": float(best_loss),
                    })
            else:
                stale += 1
            entry["best_loss"] = float(best_loss)
            entry["improved"] = bool(improved)
            epoch_logs.append(entry)
            if self.early_stopping_patience and stale >= self.early_stopping_patience:
                stopped_early = True
                break
        if self.restore_best and best_state is not None:
            self.engine.impl.load_state_dict(best_state, strict=True)
        return {
            "backend": self.engine.backend_name,
            "steps": int(self.engine.step),
            "epochs": epoch_logs,
            "step_logs": step_logs,
            "best_loss": float(best_loss),
            "best_epoch": int(best_epoch),
            "latest_eval_loss": last_eval,
            "stopped_early": bool(stopped_early),
            "checkpoint": self.checkpoint_path,
            "restored_best": bool(self.restore_best and best_state is not None),
        }

    def describe(self) -> dict:
        return {
            "backend": self.engine.backend_name,
            "train_batches": len(self.train_batches),
            "eval_batches": len(self.eval_batches or []),
            "grad_accum_steps": self.grad_accum_steps,
            "grad_clip": self.grad_clip,
            "early_stopping_patience": self.early_stopping_patience,
            "shuffle": self.shuffle,
            "seed": self.seed,
            "checkpoint": self.checkpoint_path,
        }


__all__ = ["HybridTrainer", "make_text_batches", "split_text_pairs"]