"""Amika P4 高性能推理主核组件（纯 NumPy/ndarray）。

- INT8 对称逐通道量化/反量化与量化线性层；
- 分页 KV Cache（块池 + 序列块表），支持多序列隔离与释放；
- 原生 C++/CUDA 算子信息仍由 ``native_ops.backend_info()`` 统一报告，
  未编译或未开启时自动回退 NumPy 主核。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np


def quantize_matrix_int8(weight, *, axis: int = 0) -> Tuple[np.ndarray, np.ndarray]:
    """对称逐通道量化：返回 int8 权重与 float32 scale。"""
    w = np.ascontiguousarray(np.asarray(weight, dtype=np.float32))
    if w.ndim != 2:
        raise ValueError(f"quantize_matrix_int8 需要二维矩阵，收到 {w.shape}")
    ax = 0 if int(axis) == 0 else 1
    max_abs = np.max(np.abs(w), axis=ax, keepdims=True)
    scale = np.maximum(max_abs / 127.0, 1e-8).astype(np.float32)
    q = np.rint(w / scale)
    q = np.clip(q, -127, 127).astype(np.int8)
    return q, scale.reshape(-1)


def dequantize_int8(q: np.ndarray, scale: np.ndarray, *, axis: int = 0) -> np.ndarray:
    """axis=0 表示逐列（沿行归约），axis=1 表示逐行（沿列归约）。"""
    q = np.asarray(q, dtype=np.float32)
    s = np.asarray(scale, dtype=np.float32).reshape(-1)
    if q.ndim != 2 or s.shape[0] != q.shape[1 if int(axis) == 0 else 0]:
        raise ValueError(f"量化参数不匹配: q={q.shape}, scale={s.shape}, axis={axis}")
    if int(axis) == 0:
        return q * s[None, :]
    return q * s[:, None]


def quantized_linear(x, q: np.ndarray, scale: np.ndarray, bias=None, *, axis: int = 0) -> np.ndarray:
    """用主核 ndarray 执行反量化线性层：x @ W^T + b。"""
    x = np.asarray(x, dtype=np.float32)
    w = dequantize_int8(q, scale, axis=axis).astype(np.float32)
    out = x @ w.T
    if bias is not None:
        out = out + np.asarray(bias, dtype=np.float32)
    return out.astype(np.float32, copy=False)


class PagedKVCache:
    """按块分配的 KV Cache 池，支持 batch 内多序列隔离与 O(1) 释放。"""

    def __init__(self, num_layers: int, num_heads: int, head_dim: int, *,
                 max_blocks: int = 128, block_size: int = 16, dtype=np.float32) -> None:
        for name, val in (("num_layers", num_layers), ("num_heads", num_heads),
                          ("head_dim", head_dim), ("max_blocks", max_blocks), ("block_size", block_size)):
            if int(val) < 1:
                raise ValueError(f"{name} 必须 >= 1")
        self.num_layers = int(num_layers)
        self.num_heads = int(num_heads)
        self.head_dim = int(head_dim)
        self.max_blocks = int(max_blocks)
        self.block_size = int(block_size)
        self.dtype = np.dtype(dtype)
        self.k_blocks = np.zeros(
            (self.num_layers, self.max_blocks, self.block_size, self.num_heads, self.head_dim), dtype=self.dtype)
        self.v_blocks = np.zeros_like(self.k_blocks)
        self._free: List[int] = list(range(self.max_blocks))
        self._seqs: Dict[str, dict] = {}

    def _alloc(self) -> int:
        if not self._free:
            raise MemoryError("PagedKVCache 块池已满")
        return self._free.pop()

    def append(self, seq_id: str, layer: int, k, v) -> int:
        """向指定序列/layer 追加 T 个 token 的 K/V（形状 (T,H,D)），返回新增 token 数。"""
        if not 0 <= int(layer) < self.num_layers:
            raise ValueError(f"layer 越界: {layer}")
        k = np.asarray(k, dtype=self.dtype)
        v = np.asarray(v, dtype=self.dtype)
        if k.ndim != 3 or k.shape != v.shape or k.shape[1:] != (self.num_heads, self.head_dim):
            raise ValueError(f"k/v 形状必须为 (T,{self.num_heads},{self.head_dim})，收到 {k.shape}/{v.shape}")
        t = k.shape[0]
        if t == 0:
            return 0
        st = self._seqs.setdefault(seq_id, {"tables": {}, "length": 0})
        table = st["tables"].setdefault(int(layer), [])
        pos = st["length"]
        written = 0
        while written < t:
            slot = pos % self.block_size
            if slot == 0:
                table.append(self._alloc())
            bid = table[-1]
            take = min(self.block_size - slot, t - written)
            self.k_blocks[layer, bid, slot:slot + take] = k[written:written + take]
            self.v_blocks[layer, bid, slot:slot + take] = v[written:written + take]
            pos += take
            written += take
        st["length"] += t
        return t

    def get(self, seq_id: str, layer: int) -> Tuple[np.ndarray, np.ndarray]:
        """取出该序列/layer 已缓存全部 K/V（拼接后的 ndarray）。"""
        st = self._seqs.get(seq_id)
        if st is None:
            raise KeyError(f"未知序列: {seq_id}")
        table = st["tables"].get(int(layer), [])
        length = st["length"]
        if length == 0 or not table:
            empty = np.zeros((0, self.num_heads, self.head_dim), dtype=self.dtype)
            return empty, empty.copy()
        ks = [self.k_blocks[layer, bid] for bid in table]
        vs = [self.v_blocks[layer, bid] for bid in table]
        return np.concatenate(ks, axis=0)[:length], np.concatenate(vs, axis=0)[:length]

    def length(self, seq_id: str) -> int:
        st = self._seqs.get(seq_id)
        return int(st["length"]) if st else 0

    def free(self, seq_id: str) -> bool:
        st = self._seqs.pop(seq_id, None)
        if st is None:
            return False
        for table in st["tables"].values():
            for bid in table:
                if bid not in self._free:
                    self._free.append(bid)
        return True

    def usage(self) -> dict:
        used = self.max_blocks - len(self._free)
        return {"used_blocks": used, "free_blocks": len(self._free),
                "capacity_blocks": self.max_blocks, "sequences": len(self._seqs)}


def kv_cache_attention(query, keys, values, *, scale: Optional[float] = None) -> np.ndarray:
    """使用已缓存 K/V 计算单步注意力：query (H,D)，keys/values (T,H,D)。"""
    q = np.asarray(query, dtype=np.float32)
    k = np.asarray(keys, dtype=np.float32)
    v = np.asarray(values, dtype=np.float32)
    if q.ndim != 2 or k.ndim != 3 or k.shape != v.shape or k.shape[1:] != q.shape:
        raise ValueError(f"形状不匹配: q={q.shape}, k={k.shape}, v={v.shape}")
    if k.shape[0] == 0:
        return np.zeros_like(q)
    s = scale if scale is not None else 1.0 / np.sqrt(float(q.shape[-1]))
    scores = np.einsum("hd,thd->ht", q, k) * float(s)
    scores -= np.max(scores, axis=-1, keepdims=True)
    probs = np.exp(scores)
    probs /= np.sum(probs, axis=-1, keepdims=True)
    return np.einsum("ht,thd->hd", probs, v).astype(np.float32)


__all__ = [
    "quantize_matrix_int8", "dequantize_int8", "quantized_linear",
    "PagedKVCache", "kv_cache_attention",
]