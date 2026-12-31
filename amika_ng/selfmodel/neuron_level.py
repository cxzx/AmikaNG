"""青龙神经元级（spiking neuron-level）多模态模块（2026-12-31，纯 NumPy 原型）。

目标：把多模态输入从连续嵌入进一步映射到**离散脉冲（spike）神经元**时间序列，
支持 LIF 膜电位动力学、脉冲稀疏度统计、跨模态脉冲共激活融合和轻量线性读出。
clean-room：只借鉴公开文献的方法思想，不复制任何第三方源码或权重。

文献依据（详见 docs/neuron_level_multimodal_20261231.md）：
- SpikeMLLM（arXiv:2604.18610）：模态特定时间尺度 + 时序压缩 LIF，把 MLLM 迁移到脉冲计算。
- SMM Transformer（arXiv:2608.01622）：PLMP LIF 神经元 + 脉冲共激活 token mixing + 脉冲 MoE。
- SpikeVLM（arXiv:2612.28168）：脉冲引导蒸馏，用脉冲 token 对齐连续多模态教师表示。
- Spike-driven VLA（arXiv:2609.39514）：脉冲视觉/指令编码 + 多赢家脉冲融合。

诚实边界：这是神经元级多模态**工程原型**（LIF 前向/近似反向 + 脉冲融合 + 读出），
不是已训练完成的神经形态大模型，也没有宣称达到生物神经元级智能；接入线上前必须
通过多模态任务门禁和能耗/稀疏度实测。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import numpy as np


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


@dataclass
class LIFConfig:
    steps: int = 4
    decay: float = 0.8
    threshold: float = 0.6
    surrogate_scale: float = 2.0

    def validate(self) -> None:
        if self.steps < 1:
            raise ValueError("steps 必须 >= 1")
        if not (0.0 < self.decay < 1.0):
            raise ValueError("decay 必须在 (0,1)")
        if self.threshold <= 0:
            raise ValueError("threshold 必须 > 0")


class LIFLayer:
    """多步 LIF 神经元：v_t = decay*v_{t-1} + x_t; spike_t = v_t >= threshold; 软重置。"""

    def __init__(self, config: Optional[LIFConfig] = None) -> None:
        self.cfg = config or LIFConfig()
        self.cfg.validate()
        self._cache: Optional[dict[str, np.ndarray]] = None

    def forward(self, x_seq: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
        x = np.asarray(x_seq, dtype=np.float64)
        if x.ndim != 3:
            raise ValueError(f"x_seq 形状应为 (B,T,D)，收到 {x.shape}")
        b, t, d = x.shape
        cfg = self.cfg
        v = np.zeros((b, d), dtype=np.float64)
        pre = np.zeros_like(x)
        spikes = np.zeros_like(x)
        for k in range(t):
            v = cfg.decay * v + x[:, k, :]
            pre[:, k, :] = v
            s = (v >= cfg.threshold).astype(np.float64)
            spikes[:, k, :] = s
            v = v - cfg.threshold * s
        self._cache = {"x": x, "pre": pre, "spikes": spikes}
        stats = {
            "shape": tuple(spikes.shape),
            "firing_rate": float(spikes.mean()),
            "active_ratio": float((spikes.sum(axis=1) > 0).mean()),
            "spike_count": int(spikes.sum()),
            "steps": int(t),
            "estimated_energy_proxy": float(spikes.mean() * t),
        }
        return spikes, stats

    def backward(self, d_spikes: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("必须先 forward 再 backward")
        cache = self._cache
        x, pre = cache["x"], cache["pre"]
        ds = np.asarray(d_spikes, dtype=np.float64)
        if ds.shape != x.shape:
            raise ValueError(f"d_spikes 形状应与输入一致 {x.shape}，收到 {ds.shape}")
        cfg = self.cfg
        b, t, d = x.shape
        dx = np.zeros_like(x)
        dv = np.zeros((b, d), dtype=np.float64)
        for k in range(t - 1, -1, -1):
            # 替代梯度：sigmoid 型平滑阈值导数
            sg = cfg.surrogate_scale * _sigmoid(cfg.surrogate_scale * (pre[:, k, :] - cfg.threshold))
            dv_pre = ds[:, k, :] * sg + dv
            dx[:, k, :] = dv_pre
            dv = cfg.decay * dv_pre
        return dx


def rate_encode(x: np.ndarray, steps: int = 4, *, threshold: float = 0.5,
                noise_std: float = 0.02, seed: int = 20261231) -> np.ndarray:
    """把连续特征 (B,D) 编码成脉冲序列 (B,steps,D)，基于与阈值的比较 + 固定噪声。"""
    a = np.asarray(x, dtype=np.float64)
    if a.ndim == 1:
        a = a[None, :]
    if a.ndim != 2:
        raise ValueError(f"rate_encode 需要 (B,D) 或 (D,)，收到 {a.shape}")
    if steps < 1:
        raise ValueError("steps 必须 >= 1")
    rng = np.random.default_rng(seed)
    # 归一化到 0~1 作为发放概率
    lo, hi = float(a.min()), float(a.max())
    norm = (a - lo) / (hi - lo + 1e-9)
    seq = np.zeros((a.shape[0], int(steps), a.shape[1]), dtype=np.float64)
    for k in range(int(steps)):
        prob = np.clip(norm + rng.normal(0.0, noise_std, size=a.shape), 0.0, 1.0)
        seq[:, k, :] = (prob >= threshold).astype(np.float64)
    return seq


class NeuronLevelMultimodalEncoder:
    """多模态特征 → 模态独立投影 → 脉冲编码 → LIF → 脉冲共激活融合。"""

    def __init__(self, d_model: int = 16, config: Optional[LIFConfig] = None, seed: int = 20261231) -> None:
        self.d_model = int(d_model)
        self.cfg = config or LIFConfig()
        self.cfg.validate()
        self.rng = np.random.default_rng(seed)
        self._proj: dict[str, np.ndarray] = {}
        self._lif = LIFLayer(self.cfg)

    def _project(self, modality: str, x: np.ndarray) -> np.ndarray:
        a = np.asarray(x, dtype=np.float64)
        if a.ndim == 1:
            a = a[None, :]
        if a.ndim != 2:
            raise ValueError(f"模态 {modality} 输入应为 (B,feat)，收到 {a.shape}")
        if modality not in self._proj or self._proj[modality].shape[0] != a.shape[1]:
            self._proj[modality] = self.rng.normal(0.0, 1.0 / np.sqrt(a.shape[1]),
                                                   size=(a.shape[1], self.d_model))
        return a @ self._proj[modality]

    def forward(self, inputs: dict[str, np.ndarray]) -> dict[str, Any]:
        if not inputs:
            raise ValueError("至少需要一个模态输入")
        batch = None
        per_mod: dict[str, dict[str, Any]] = {}
        fused = None
        for name, raw in inputs.items():
            z = self._project(name, raw)
            if batch is None:
                batch = z.shape[0]
            elif z.shape[0] != batch:
                raise ValueError("各模态 batch 必须一致")
            # 连续特征按时间步重复并加衰减系数，形成 LIF 输入电流
            seq = np.repeat(z[:, None, :], self.cfg.steps, axis=1)
            seq = seq * np.linspace(0.6, 1.2, self.cfg.steps)[None, :, None]
            spikes, stats = self._lif.forward(seq)
            per_mod[name] = {"spikes": spikes, "stats": stats}
            fused = spikes if fused is None else fused + spikes
        fused = fused / float(len(inputs))
        # 跨模态共激活门控（SMM/SMSA 思想简化版）：只保留至少两个模态同时发放的通道
        if len(inputs) > 1:
            stack = np.stack([per_mod[n]["spikes"] for n in inputs], axis=0)
            coact = (stack.sum(axis=0) >= 2).astype(np.float64)
            gated = fused * coact
        else:
            coact = np.ones_like(fused)
            gated = fused
        stats = {
            "shape": tuple(gated.shape),
            "firing_rate": float(gated.mean()),
            "coactivation_ratio": float(coact.mean()),
            "modalities": list(inputs.keys()),
            "per_modality_firing_rate": {n: per_mod[n]["stats"]["firing_rate"] for n in inputs},
            "estimated_energy_proxy": float(gated.mean() * self.cfg.steps),
        }
        return {"spikes": gated, "modality_spikes": {n: per_mod[n]["spikes"] for n in inputs},
                "stats": stats}


class NeuronLevelReadout:
    """脉冲率特征 → 线性分类器（逻辑回归，NumPy 自研，用于验证模块可训练）。"""

    def __init__(self, n_classes: int = 2, lr: float = 0.2, seed: int = 20261231) -> None:
        self.n_classes = int(n_classes)
        self.lr = float(lr)
        self.rng = np.random.default_rng(seed)
        self.W: Optional[np.ndarray] = None
        self.b: Optional[np.ndarray] = None
        self.loss_history: list[float] = []

    def fit(self, features: np.ndarray, y: np.ndarray, epochs: int = 80) -> "NeuronLevelReadout":
        x = np.asarray(features, dtype=np.float64)
        if x.ndim != 2:
            raise ValueError("features 应为 (N,D)")
        labels = np.asarray(y, dtype=np.int64).reshape(-1)
        n, d = x.shape
        self.W = np.zeros((d, self.n_classes), dtype=np.float64)
        self.b = np.zeros(self.n_classes, dtype=np.float64)
        yy = np.eye(self.n_classes)[labels]
        self.loss_history = []
        for _ in range(int(epochs)):
            logits = x @ self.W + self.b
            logits -= logits.max(axis=1, keepdims=True)
            probs = np.exp(logits) / np.exp(logits).sum(axis=1, keepdims=True)
            loss = float(-np.mean(np.log(probs[np.arange(n), labels] + 1e-9)))
            self.loss_history.append(loss)
            grad = (probs - yy) / max(1, n)
            self.W -= self.lr * (x.T @ grad)
            self.b -= self.lr * grad.sum(axis=0)
        return self

    def predict(self, features: np.ndarray) -> np.ndarray:
        if self.W is None or self.b is None:
            raise RuntimeError("请先 fit")
        x = np.asarray(features, dtype=np.float64)
        return np.argmax(x @ self.W + self.b, axis=1)

    def accuracy(self, features: np.ndarray, y: np.ndarray) -> float:
        return float((self.predict(features) == np.asarray(y).reshape(-1)).mean())


def spiking_summary() -> dict[str, Any]:
    cfg = LIFConfig()
    return {"ok": True, "engine": "amika-neuron-level-lif", "lif": cfg.__dict__,
            "status": "工程原型：LIF 前向/替代梯度反向/脉冲共激活融合/线性读出",
            "honesty": "未完成神经形态规模训练与线上门禁，不宣称生物神经元级智能"}


__all__ = ["LIFConfig", "LIFLayer", "rate_encode", "NeuronLevelMultimodalEncoder",
           "NeuronLevelReadout", "spiking_summary"]
