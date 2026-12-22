"""Amika P3 规模扩展原语（纯 NumPy/ndarray 主核）。

- Nano / Small / Medium / Large 配置档位与参数量/内存估算；
- ``MoEExperts`` 混合专家层（软路由 + 负载均衡辅助损失、显式前向/反向）；
- 分块因果注意力（与全量注意力数值一致，降低长上下文峰值内存）；
- 多模态统一 token 打包（文本/图像/音频向量 + modality id）。
"""
from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

from . import nn

MODEL_PROFILES: Dict[str, dict] = {
    "nano": {"d_model": 64, "n_layers": 2, "n_heads": 4, "d_ff": 160, "max_seq": 128},
    "small": {"d_model": 256, "n_layers": 6, "n_heads": 8, "d_ff": 768, "max_seq": 512},
    "medium": {"d_model": 768, "n_layers": 12, "n_heads": 12, "d_ff": 3072, "max_seq": 2048},
    "large": {"d_model": 2048, "n_layers": 24, "n_heads": 16, "d_ff": 8192, "max_seq": 8192},
}


def get_profile(name: str = "nano") -> dict:
    key = str(name or "nano").strip().lower()
    if key not in MODEL_PROFILES:
        raise ValueError(f"未知模型档位: {name!r}，可选 {sorted(MODEL_PROFILES)}")
    return dict(MODEL_PROFILES[key])


def estimate_resources(name_or_config="nano", *, vocab_size: int = 32000, experts: int = 1) -> dict:
    """估算 Transformer 参数量与推理/训练内存（字节，按 ndarray 连续存储）。"""
    cfg = get_profile(name_or_config) if isinstance(name_or_config, str) else dict(name_or_config)
    d = int(cfg.get("d_model", 64))
    layers = int(cfg.get("n_layers", 2))
    ff = int(cfg.get("d_ff", 4 * d))
    e = max(1, int(experts))
    # 每层：注意力 qkv/o + 每专家 SwiGLU 三个矩阵；词嵌入与输出头（若共享可减半，这里保守计两份）。
    per_layer = 4 * d * d + e * 3 * d * ff
    params = layers * per_layer + 2 * int(vocab_size) * d
    return {
        "profile": str(name_or_config) if isinstance(name_or_config, str) else "custom",
        "config": cfg,
        "experts": e,
        "parameters": int(params),
        "fp32_bytes": int(params * 4),
        "fp16_bytes": int(params * 2),
        "int8_bytes": int(params),
        "kv_cache_bytes_per_token": int(layers * 2 * d * 4),
    }


class MoEExperts(nn.Module):
    """混合专家前馈层：共享 router + 多个 SwiGLU 专家，纯 ndarray 前反向。"""

    def __init__(self, d_model: int, n_experts: int = 4, *, rng=None) -> None:
        super().__init__()
        if int(d_model) < 1 or int(n_experts) < 1:
            raise ValueError("d_model 与 n_experts 必须为正整数")
        self.d_model = int(d_model)
        self.n_experts = int(n_experts)
        rng = rng if rng is not None else np.random.default_rng(0)
        self.router = nn.Linear(self.d_model, self.n_experts, bias=False, rng=rng)
        self._modules.append(self.router)
        self.experts = []
        for _ in range(self.n_experts):
            expert = nn.Sequential(
                nn.Linear(self.d_model, self.d_model, rng=rng),
                nn.GELU(),
                nn.Linear(self.d_model, self.d_model, rng=rng),
            )
            self._modules.append(expert)
            self.experts.append(expert)
        self._cache = None
        self.aux_loss = 0.0

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.shape[-1] != self.d_model:
            raise ValueError(f"MoEExperts 需要最后一维 {self.d_model}，收到 {x.shape}")
        flat = x.reshape(-1, self.d_model)
        logits = self.router.forward(flat)
        z = logits - np.max(logits, axis=-1, keepdims=True)
        probs = np.exp(z)
        probs = probs / np.sum(probs, axis=-1, keepdims=True)
        outs = [ex.forward(flat) for ex in self.experts]
        y = np.zeros_like(flat)
        for i, out in enumerate(outs):
            y += probs[:, i:i + 1] * out
        # Switch-style load balancing: E * sum(mean(probs) * fraction_tokens)
        frac = np.bincount(np.argmax(probs, axis=-1), minlength=self.n_experts).astype(np.float64) / max(1, len(flat))
        self.aux_loss = float(self.n_experts * np.sum(np.mean(probs, axis=0) * frac))
        self._cache = (flat, probs, outs)
        return y.reshape(x.shape)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("MoEExperts.backward 之前必须先 forward")
        flat, probs, outs = self._cache
        dflat = np.asarray(dout, dtype=np.float64).reshape(-1, self.d_model)
        dx = np.zeros_like(flat)
        dprobs = np.zeros_like(probs)
        for i, ex in enumerate(self.experts):
            d_ex = dflat * probs[:, i:i + 1]
            dx += ex.backward(d_ex) * probs[:, i:i + 1]
            dprobs[:, i] = np.sum(dflat * outs[i], axis=-1)
        dlogits = probs * (dprobs - np.sum(dprobs * probs, axis=-1, keepdims=True))
        dx += self.router.backward(dlogits)
        self._cache = None
        return dx.reshape(np.asarray(dout).shape)


def chunked_causal_attention(q: np.ndarray, k: np.ndarray, v: np.ndarray, *, block_size: int = 64) -> np.ndarray:
    """分块因果注意力：q/k/v 形状 (T, D) 或 (B, H, T, D)，与全量因果注意力数值一致。"""
    q = np.asarray(q, dtype=np.float64)
    k = np.asarray(k, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    if q.ndim == 3:
        q = q[None, ...]
        k = k[None, ...]
        v = v[None, ...]
    if q.ndim != 4 or k.shape != q.shape or v.shape != q.shape:
        raise ValueError(f"chunked_causal_attention 需要 (T,D) 或同形状 (B,H,T,D)，收到 {q.shape}/{k.shape}/{v.shape}")
    b, h, t, d = q.shape
    if int(block_size) < 1:
        raise ValueError("block_size 必须 >= 1")
    scale = 1.0 / np.sqrt(float(d))
    out = np.zeros((b, h, t, d), dtype=np.float64)
    bsize = int(block_size)
    for start in range(0, t, bsize):
        end = min(t, start + bsize)
        scores = np.matmul(q[:, :, start:end, :], np.swapaxes(k[:, :, :end, :], -1, -2)) * scale
        positions_q = np.arange(start, end)[:, None]
        positions_k = np.arange(0, end)[None, :]
        scores = np.where(positions_k <= positions_q, scores, -1e30)
        mx = np.max(scores, axis=-1, keepdims=True)
        ex = np.exp(scores - mx)
        probs = ex / np.sum(ex, axis=-1, keepdims=True)
        out[:, :, start:end, :] = np.matmul(probs, v[:, :, :end, :])
    return out


def pack_multimodal_tokens(streams: Dict[str, np.ndarray], *, dim: int) -> Tuple[np.ndarray, np.ndarray]:
    """把不同模态的向量序列拼成统一 token 矩阵，并返回每个 token 的 modality id。"""
    if not isinstance(streams, dict) or not streams:
        raise ValueError("streams 必须是非空字典 {modality: ndarray}")
    order = list(streams.keys())
    vectors = []
    ids = []
    for idx, name in enumerate(order):
        arr = np.asarray(streams[name], dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        if arr.ndim != 2 or arr.shape[1] != int(dim):
            raise ValueError(f"模态 {name!r} 形状必须为 (L, {dim})，收到 {arr.shape}")
        vectors.append(arr)
        ids.append(np.full((arr.shape[0],), idx, dtype=np.int32))
    return np.concatenate(vectors, axis=0), np.concatenate(ids, axis=0)


__all__ = [
    "MODEL_PROFILES", "get_profile", "estimate_resources", "MoEExperts",
    "chunked_causal_attention", "pack_multimodal_tokens",
]