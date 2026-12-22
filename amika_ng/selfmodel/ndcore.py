"""AmikaNG 自研 NumPy/ndarray 主核算子入口（0.38.0）。

所有计算均以 ``numpy.ndarray`` 为唯一张量类型，不依赖第三方深度学习框架：
- 矩阵乘 / 批量矩阵乘
- 逐元素激活（ReLU / GELU / SiLU）
- Softmax / LogSoftmax / LayerNorm / RMSNorm
- 缩放点积注意力（含可选因果掩码）
- Top-K 检索与余弦相似度检索
这些函数是 ``selfmodel.nn`` 与各能力模块共享的 NumPy 主核原语；原生 C++/CUDA
算子层仅作为显式开启的加速插件，不改变本模块的 ndarray 语义。
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

NDArray = np.ndarray


def as_array(value, dtype=np.float32) -> np.ndarray:
    """统一转为连续的 numpy.ndarray。"""
    return np.ascontiguousarray(np.asarray(value, dtype=dtype))


def matmul(a, b) -> np.ndarray:
    """二维矩阵乘，返回 float32 ndarray。"""
    a = as_array(a); b = as_array(b)
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != b.shape[0]:
        raise ValueError(f"matmul 形状不匹配: {a.shape} @ {b.shape}")
    return (a @ b).astype(np.float32, copy=False)


def batch_matmul(a, b) -> np.ndarray:
    """批量矩阵乘：支持 (..., M, K) @ (..., K, N) / (M, K) @ (B, K, N)。"""
    a = as_array(a); b = as_array(b)
    if a.ndim == 2 and b.ndim == 3:
        return np.einsum("mk,bkn->bmn", a, b, optimize=True).astype(np.float32, copy=False)
    if a.shape[-1] != b.shape[-2]:
        raise ValueError(f"batch_matmul 形状不匹配: {a.shape} @ {b.shape}")
    return np.matmul(a, b).astype(np.float32, copy=False)


def relu(x) -> np.ndarray:
    x = as_array(x)
    return np.maximum(x, 0.0).astype(np.float32, copy=False)


def gelu(x) -> np.ndarray:
    x = as_array(x)
    # tanh 近似，纯 NumPy ndarray 运算
    c = np.float32(np.sqrt(2.0 / np.pi))
    return (0.5 * x * (1.0 + np.tanh(c * (x + 0.044715 * x ** 3)))).astype(np.float32, copy=False)


def silu(x) -> np.ndarray:
    x = as_array(x)
    sig = 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))
    return (x * sig).astype(np.float32, copy=False)


def softmax(x, axis: int = -1) -> np.ndarray:
    x = as_array(x)
    shifted = x - np.max(x, axis=axis, keepdims=True)
    exp = np.exp(shifted)
    return (exp / np.maximum(exp.sum(axis=axis, keepdims=True), 1e-12)).astype(np.float32, copy=False)


def log_softmax(x, axis: int = -1) -> np.ndarray:
    x = as_array(x)
    mx = np.max(x, axis=axis, keepdims=True)
    logsum = np.log(np.exp(x - mx).sum(axis=axis, keepdims=True)) + mx
    return (x - logsum).astype(np.float32, copy=False)


def layernorm(x, weight=None, bias=None, eps: float = 1e-5) -> np.ndarray:
    x = as_array(x)
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    out = (x - mean) / np.sqrt(var + np.float32(eps))
    if weight is not None:
        out = out * as_array(weight)
    if bias is not None:
        out = out + as_array(bias)
    return out.astype(np.float32, copy=False)


def rmsnorm(x, weight=None, eps: float = 1e-6) -> np.ndarray:
    x = as_array(x)
    ms = (x * x).mean(axis=-1, keepdims=True)
    out = x / np.sqrt(ms + np.float32(eps))
    if weight is not None:
        out = out * as_array(weight)
    return out.astype(np.float32, copy=False)


def scaled_dot_product_attention(q, k, v, *, causal: bool = False,
                                 scale: Optional[float] = None) -> Tuple[np.ndarray, np.ndarray]:
    """缩放点积注意力，输入形状 (..., T, D)，返回 (输出, 注意力权重)。"""
    q = as_array(q); k = as_array(k); v = as_array(v)
    d = q.shape[-1]
    s = float(scale if scale is not None else 1.0 / np.sqrt(d))
    scores = np.matmul(q, np.swapaxes(k, -1, -2)) * np.float32(s)
    if causal:
        n = q.shape[-2]
        mask = np.triu(np.ones((n, n), dtype=bool), k=1)
        scores = np.where(mask, np.float32(-1e9), scores)
    weights = softmax(scores, axis=-1)
    out = np.matmul(weights, v).astype(np.float32, copy=False)
    return out, weights


def cosine_similarity(query, matrix, eps: float = 1e-8) -> np.ndarray:
    """单向量 query (D,) 对矩阵 matrix (N, D) 的余弦相似度。"""
    q = as_array(query).reshape(1, -1)
    m = as_array(matrix)
    if m.ndim == 1:
        m = m.reshape(1, -1)
    qn = q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), eps)
    mn = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), eps)
    return (mn @ qn[0]).astype(np.float32, copy=False)


def topk(scores, k: int) -> list[Tuple[int, float]]:
    """返回按分数降序的前 k 个 (索引, 分数)。"""
    arr = as_array(scores).reshape(-1)
    k = max(0, min(int(k), arr.size))
    if k == 0:
        return []
    idx = np.argpartition(-arr, k - 1)[:k]
    idx = idx[np.argsort(-arr[idx], kind="stable")]
    return [(int(i), float(arr[i])) for i in idx]


def describe() -> dict:
    return {
        "primary_backend": "numpy_primary",
        "tensor_type": "numpy.ndarray",
        "numpy_version": np.__version__,
        "dtype": "float32",
        "ops": ["matmul", "batch_matmul", "relu", "gelu", "silu", "softmax",
                "log_softmax", "layernorm", "rmsnorm", "scaled_dot_product_attention",
                "cosine_similarity", "topk"],
        "external_ml_dependencies": [],
    }