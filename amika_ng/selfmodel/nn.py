"""Amika 自研 NumPy 模型工具箱（主核心层框架，显式前向/反向）。

参考 ``numpy-ml`` 的分层思路，但全部代码为本工程原创实现：
  * Module/Param 统一参数、梯度、训练/评估模式与子模块管理；
  * Linear、LayerNorm、RMSNorm、GELU、ReLU、Softmax、Dropout、Embedding、
    CausalSelfAttention、Sequential 等基础层；
  * SGD(momentum)、Adam/AdamW 优化器与 Xavier/He 初始化；
  * 每个层都可独立做数值梯度校验，供混动后端（PyTorch/JAX/C++/CUDA）对齐。

设计约定：默认 float64，方便梯度检查；部署时可按需转 float32。
"""
from __future__ import annotations

import itertools
import json
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np


class Param:
    """可训练参数：保存 data 与累积梯度 grad。"""

    def __init__(self, data, name: str = "param"):
        self.data = np.asarray(data, dtype=np.float64).copy()
        self.grad = np.zeros_like(self.data)
        self.name = name

    def zero_grad(self) -> None:
        self.grad.fill(0.0)

    @property
    def shape(self) -> Tuple[int, ...]:
        return self.data.shape


class Module:
    """所有层的基类：子类实现 forward / backward，并可递归管理子模块。"""

    def __init__(self) -> None:
        self.training = True
        self._modules: List["Module"] = []

    def __call__(self, *args, **kwargs):
        return self.forward(*args, **kwargs)

    def forward(self, *args, **kwargs):
        raise NotImplementedError

    def backward(self, dout):
        raise NotImplementedError

    def local_parameters(self) -> List[Tuple[str, Param]]:
        return []

    def child_modules(self) -> List["Module"]:
        return list(self._modules)

    def parameters(self, prefix: str = "") -> List[Tuple[str, Param]]:
        out: List[Tuple[str, Param]] = []
        for name, p in self.local_parameters():
            out.append((prefix + name, p))
        for i, child in enumerate(self._modules):
            out.extend(child.parameters(prefix + f"{i}."))
        return out

    def named_parameters(self) -> List[Tuple[str, Param]]:
        return self.parameters("")

    def zero_grad(self) -> None:
        for _, p in self.parameters():
            p.zero_grad()

    def train(self, mode: bool = True) -> "Module":
        self.training = mode
        for child in self._modules:
            child.train(mode)
        return self

    def eval(self) -> "Module":
        return self.train(False)


def xavier_uniform(shape: Tuple[int, int], rng: Optional[np.random.Generator] = None) -> np.ndarray:
    rng = rng or np.random.default_rng(0)
    fan_in, fan_out = shape
    limit = np.sqrt(6.0 / max(1, fan_in + fan_out))
    return rng.uniform(-limit, limit, size=shape)


def xavier_normal(shape: Tuple[int, int], rng: Optional[np.random.Generator] = None) -> np.ndarray:
    rng = rng or np.random.default_rng(0)
    fan_in, fan_out = shape
    std = np.sqrt(2.0 / max(1, fan_in + fan_out))
    return rng.normal(0.0, std, size=shape)


def he_normal(shape: Tuple[int, int], rng: Optional[np.random.Generator] = None) -> np.ndarray:
    rng = rng or np.random.default_rng(0)
    fan_in, _ = shape
    return rng.normal(0.0, np.sqrt(2.0 / max(1, fan_in)), size=shape)


class Linear(Module):
    def __init__(self, in_features: int, out_features: int, bias: bool = True,
                 rng: Optional[np.random.Generator] = None, init: str = "xavier"):
        super().__init__()
        self.in_features = in_features
        self.out_features = out_features
        self.use_bias = bias
        shape = (in_features, out_features)
        if init == "xavier":
            w = xavier_uniform(shape, rng)
        elif init == "he":
            w = he_normal(shape, rng)
        else:
            raise ValueError(f"未知初始化: {init}")
        self.W = Param(w, "W")
        self.b = Param(np.zeros(out_features), "b") if bias else None
        self._x: Optional[np.ndarray] = None

    def local_parameters(self):
        out = [("W", self.W)]
        if self.b is not None:
            out.append(("b", self.b))
        return out

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._x = x
        y = x @ self.W.data
        if self.b is not None:
            y = y + self.b.data
        return y

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._x is None:
            raise RuntimeError("Linear.backward 之前必须先调用 forward")
        dout = np.asarray(dout, dtype=np.float64)
        x2 = self._x.reshape(-1, self.in_features)
        d2 = dout.reshape(-1, self.out_features)
        self.W.grad += x2.T @ d2
        if self.b is not None:
            self.b.grad += d2.sum(axis=0)
        return dout @ self.W.data.T


class ReLU(Module):
    def __init__(self) -> None:
        super().__init__()
        self._mask: Optional[np.ndarray] = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._mask = x > 0
        return x * self._mask

    def backward(self, dout: np.ndarray) -> np.ndarray:
        return dout * self._mask


class GELU(Module):
    """GELU（tanh 近似），导数显式写出，兼容低配 NumPy。"""

    C = float(np.sqrt(2.0 / np.pi))

    def __init__(self) -> None:
        super().__init__()
        self._x: Optional[np.ndarray] = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._x = x
        u = self.C * (x + 0.044715 * x ** 3)
        return 0.5 * x * (1.0 + np.tanh(u))

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x = self._x
        u = self.C * (x + 0.044715 * x ** 3)
        t = np.tanh(u)
        du = self.C * (1.0 + 3.0 * 0.044715 * x ** 2)
        dy = 0.5 * (1.0 + t) + 0.5 * x * (1.0 - t ** 2) * du
        return dout * dy


class Softmax(Module):
    def __init__(self, axis: int = -1) -> None:
        super().__init__()
        self.axis = axis
        self._probs: Optional[np.ndarray] = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        m = np.max(x, axis=self.axis, keepdims=True)
        e = np.exp(x - m)
        p = e / np.sum(e, axis=self.axis, keepdims=True)
        self._probs = p
        return p

    def backward(self, dout: np.ndarray) -> np.ndarray:
        p = self._probs
        return p * (dout - np.sum(dout * p, axis=self.axis, keepdims=True))


class LayerNorm(Module):
    def __init__(self, normalized_shape: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.dim = normalized_shape
        self.eps = eps
        self.gamma = Param(np.ones(normalized_shape), "gamma")
        self.beta = Param(np.zeros(normalized_shape), "beta")
        self._x: Optional[np.ndarray] = None
        self._mean: Optional[np.ndarray] = None
        self._inv: Optional[np.ndarray] = None
        self._xhat: Optional[np.ndarray] = None

    def local_parameters(self):
        return [("gamma", self.gamma), ("beta", self.beta)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._x = x
        mean = x.mean(axis=-1, keepdims=True)
        var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
        inv = 1.0 / np.sqrt(var + self.eps)
        xhat = (x - mean) * inv
        self._mean, self._inv, self._xhat = mean, inv, xhat
        return xhat * self.gamma.data + self.beta.data

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x = self._x
        inv = self._inv
        xhat = self._xhat
        reduce_axes = tuple(range(x.ndim - 1))
        self.gamma.grad += np.sum(dout * xhat, axis=reduce_axes)
        self.beta.grad += np.sum(dout, axis=reduce_axes)
        dxhat = dout * self.gamma.data
        n = x.shape[-1]
        dvar = np.sum(dxhat * (x - self._mean) * (-0.5 * inv ** 3), axis=-1, keepdims=True)
        dmean = np.sum(dxhat * (-inv), axis=-1, keepdims=True) + dvar * np.sum(-2.0 * (x - self._mean), axis=-1, keepdims=True) / n
        return dxhat * inv + dvar * 2.0 * (x - self._mean) / n + dmean / n


class RMSNorm(Module):
    def __init__(self, normalized_shape: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.dim = normalized_shape
        self.eps = eps
        self.gamma = Param(np.ones(normalized_shape), "gamma")
        self._x: Optional[np.ndarray] = None
        self._inv: Optional[np.ndarray] = None
        self._xhat: Optional[np.ndarray] = None

    def local_parameters(self):
        return [("gamma", self.gamma)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._x = x
        inv = 1.0 / np.sqrt(np.mean(x ** 2, axis=-1, keepdims=True) + self.eps)
        xhat = x * inv
        self._inv, self._xhat = inv, xhat
        return xhat * self.gamma.data

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x = self._x
        inv = self._inv
        xhat = self._xhat
        reduce_axes = tuple(range(x.ndim - 1))
        self.gamma.grad += np.sum(dout * xhat, axis=reduce_axes)
        g = dout * self.gamma.data
        n = x.shape[-1]
        dot = np.sum(g * x, axis=-1, keepdims=True)
        return inv * g - (inv ** 3) * x * dot / n


class Dropout(Module):
    def __init__(self, p: float = 0.1, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        if not 0.0 <= p < 1.0:
            raise ValueError("dropout p 必须在 [0, 1) 内")
        self.p = float(p)
        self.rng = rng or np.random.default_rng(0)
        self._mask: Optional[np.ndarray] = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if (not self.training) or self.p == 0.0:
            self._mask = None
            return x
        keep = 1.0 - self.p
        self._mask = (self.rng.random(x.shape) < keep).astype(np.float64) / keep
        return x * self._mask

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._mask is None:
            return dout
        return dout * self._mask


class Embedding(Module):
    def __init__(self, vocab_size: int, dim: int, rng: Optional[np.random.Generator] = None,
                 std: float = 0.02) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.vocab_size, self.dim = vocab_size, dim
        self.W = Param(rng.normal(0.0, std, size=(vocab_size, dim)), "W")
        self._idx: Optional[np.ndarray] = None

    def local_parameters(self):
        return [("W", self.W)]

    def forward(self, idx: np.ndarray) -> np.ndarray:
        idx = np.asarray(idx, dtype=np.int64)
        self._idx = idx
        return self.W.data[idx]

    def backward(self, dout: np.ndarray) -> None:
        np.add.at(self.W.grad, self._idx.reshape(-1), dout.reshape(-1, self.dim))
        return None


def causal_mask(seq_len: int) -> np.ndarray:
    """上三角为 True（需要屏蔽的位置），形状 (T, T)。"""
    return np.triu(np.ones((seq_len, seq_len), dtype=bool), k=1)


class CausalSelfAttention(Module):
    """单头因果自注意力（显式反向），用于主核心注意力层梯度校验与教学/小模型。"""

    def __init__(self, d_model: int, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        self.d_model = d_model
        rng = rng or np.random.default_rng(0)
        self.Wq = Param(xavier_uniform((d_model, d_model), rng), "Wq")
        self.Wk = Param(xavier_uniform((d_model, d_model), rng), "Wk")
        self.Wv = Param(xavier_uniform((d_model, d_model), rng), "Wv")
        self.Wo = Param(xavier_uniform((d_model, d_model), rng), "Wo")
        self._cache = None

    def local_parameters(self):
        return [("Wq", self.Wq), ("Wk", self.Wk), ("Wv", self.Wv), ("Wo", self.Wo)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        q = x @ self.Wq.data
        k = x @ self.Wk.data
        v = x @ self.Wv.data
        scores = (q @ np.swapaxes(k, -1, -2)) / np.sqrt(self.d_model)
        mask = causal_mask(x.shape[-2])
        scores = np.where(mask, -1e30, scores)
        m = np.max(scores, axis=-1, keepdims=True)
        e = np.exp(scores - m)
        probs = e / np.sum(e, axis=-1, keepdims=True)
        out = probs @ v
        y = out @ self.Wo.data
        self._cache = (x, q, k, v, probs, out)
        return y

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x, q, k, v, probs, out = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        d = self.d_model
        x2 = x.reshape(-1, d)
        out2 = out.reshape(-1, d)
        dout2 = dout.reshape(-1, d)
        self.Wo.grad += out2.T @ dout2
        dout_x = dout @ self.Wo.data.T  # (..., T, D)
        dprobs = dout_x @ np.swapaxes(v, -1, -2)
        dv = np.swapaxes(probs, -1, -2) @ dout_x
        dscores = probs * (dprobs - np.sum(dprobs * probs, axis=-1, keepdims=True))
        dscores = dscores / np.sqrt(d)
        dq = dscores @ k
        dk = np.swapaxes(dscores, -1, -2) @ q
        dq2, dk2, dv2 = dq.reshape(-1, d), dk.reshape(-1, d), dv.reshape(-1, d)
        self.Wq.grad += x2.T @ dq2
        self.Wk.grad += x2.T @ dk2
        self.Wv.grad += x2.T @ dv2
        return dq @ self.Wq.data.T + dk @ self.Wk.data.T + dv @ self.Wv.data.T


class MultiHeadAttention(Module):
    """多头因果自注意力（显式前向/反向），生产级 Transformer 注意力的主核心实现。"""

    def __init__(self, d_model: int, num_heads: int, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        if d_model % num_heads != 0:
            raise ValueError("d_model 必须能被 num_heads 整除")
        self.d_model = d_model
        self.num_heads = num_heads
        self.head_dim = d_model // num_heads
        rng = rng or np.random.default_rng(0)
        self.Wq = Param(xavier_uniform((d_model, d_model), rng), "Wq")
        self.Wk = Param(xavier_uniform((d_model, d_model), rng), "Wk")
        self.Wv = Param(xavier_uniform((d_model, d_model), rng), "Wv")
        self.Wo = Param(xavier_uniform((d_model, d_model), rng), "Wo")
        self._cache = None

    def local_parameters(self):
        return [("Wq", self.Wq), ("Wk", self.Wk), ("Wv", self.Wv), ("Wo", self.Wo)]

    def _split_heads(self, t: np.ndarray) -> np.ndarray:
        b, tlen, _ = t.shape
        return t.reshape(b, tlen, self.num_heads, self.head_dim).transpose(0, 2, 1, 3)

    def _merge_heads(self, t: np.ndarray) -> np.ndarray:
        b, h, tlen, hd = t.shape
        return t.transpose(0, 2, 1, 3).reshape(b, tlen, h * hd)

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        b, tlen, d = x.shape
        q = self._split_heads(x @ self.Wq.data)
        k = self._split_heads(x @ self.Wk.data)
        v = self._split_heads(x @ self.Wv.data)
        scores = (q @ np.swapaxes(k, -1, -2)) / np.sqrt(self.head_dim)
        scores = np.where(causal_mask(tlen), -1e30, scores)
        m = np.max(scores, axis=-1, keepdims=True)
        e = np.exp(scores - m)
        probs = e / np.sum(e, axis=-1, keepdims=True)
        attn = probs @ v
        merged = self._merge_heads(attn)
        y = merged @ self.Wo.data
        self._cache = (x, q, k, v, probs, merged)
        return y

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x, q, k, v, probs, merged = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        b, tlen, d = x.shape
        x2 = x.reshape(-1, d)
        dout2 = dout.reshape(-1, d)
        self.Wo.grad += merged.reshape(-1, d).T @ dout2
        dmerged = (dout @ self.Wo.data.T).reshape(b, tlen, self.num_heads, self.head_dim)
        dattn = dmerged.transpose(0, 2, 1, 3)
        dprobs = dattn @ np.swapaxes(v, -1, -2)
        dv = np.swapaxes(probs, -1, -2) @ dattn
        dscores = probs * (dprobs - np.sum(dprobs * probs, axis=-1, keepdims=True))
        dscores = dscores / np.sqrt(self.head_dim)
        dq = dscores @ k
        dk = np.swapaxes(dscores, -1, -2) @ q
        dq_m = self._merge_heads(dq).reshape(-1, d)
        dk_m = self._merge_heads(dk).reshape(-1, d)
        dv_m = self._merge_heads(dv).reshape(-1, d)
        self.Wq.grad += x2.T @ dq_m
        self.Wk.grad += x2.T @ dk_m
        self.Wv.grad += x2.T @ dv_m
        return ((dq_m @ self.Wq.data.T) + (dk_m @ self.Wk.data.T) + (dv_m @ self.Wv.data.T)).reshape(b, tlen, d)


class SwiGLU(Module):
    """SwiGLU 前馈层：silu(x Wg) * (x Wu) -> Wd，现代大模型常用 FFN 结构。

    clamp_limit（可选，clean-room 借鉴 gpt-oss SwiGLU 限幅思想，自研实现）：
    门控支路上限幅、线性支路 ±限幅，抑制极端预激活 destabilize 训练；
    限幅区外梯度为 0。默认 None = 不限幅（行为与旧版完全一致）。
    """

    def __init__(self, dim: int, hidden_dim: int, rng: Optional[np.random.Generator] = None,
                 clamp_limit: Optional[float] = None) -> None:
        super().__init__()
        self.dim, self.hidden_dim = dim, hidden_dim
        self.clamp_limit = float(clamp_limit) if clamp_limit else None
        rng = rng or np.random.default_rng(0)
        self.Wg = Param(xavier_uniform((dim, hidden_dim), rng), "Wg")
        self.Wu = Param(xavier_uniform((dim, hidden_dim), rng), "Wu")
        self.Wd = Param(xavier_uniform((hidden_dim, dim), rng), "Wd")
        self._cache = None

    def local_parameters(self):
        return [("Wg", self.Wg), ("Wu", self.Wu), ("Wd", self.Wd)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        old_shape = x.shape
        x2 = x.reshape(-1, self.dim)
        gate_raw = x2 @ self.Wg.data
        up_raw = x2 @ self.Wu.data
        lim = self.clamp_limit
        if lim is not None:
            gate = np.minimum(gate_raw, lim)
            up = np.clip(up_raw, -lim, lim)
            mg = (gate_raw < lim).astype(np.float64)
            mu = (np.abs(up_raw) < lim).astype(np.float64)
        else:
            gate, up, mg, mu = gate_raw, up_raw, None, None
        sig = 1.0 / (1.0 + np.exp(-gate))
        silu = gate * sig
        h = silu * up
        y = h @ self.Wd.data
        self._cache = (x2, old_shape, gate, up, sig, silu, h, mg, mu)
        return y.reshape(old_shape[:-1] + (self.dim,))

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x2, old_shape, gate, up, sig, silu, h, mg, mu = self._cache
        d2 = np.asarray(dout, dtype=np.float64).reshape(-1, self.dim)
        self.Wd.grad += h.T @ d2
        dh = d2 @ self.Wd.data.T
        dsilu = dh * up
        dup = dh * silu
        dgate = dsilu * sig * (1.0 + gate * (1.0 - sig))
        if mg is not None:
            dgate = dgate * mg
            dup = dup * mu
        self.Wg.grad += x2.T @ dgate
        self.Wu.grad += x2.T @ dup
        dx = dgate @ self.Wg.data.T + dup @ self.Wu.data.T
        return dx.reshape(old_shape)


class SiTUGLU(Module):
    """SiTU-GLU 前馈层（clean-room 借鉴 Kimi K3 论文 §2.3.2 的思想，自研 NumPy 实现）。

    gate = β1·tanh((x Wg)/β1)，up = β2·tanh((x Wu)/β2)，h = gate ⊙ up，y = h Wd。
    两条支路都被 tanh 饱和封顶（|h| ≤ β1·β2），原点附近近似旧式门控，正区间不再无界增长，
    用来抑制深层/专家 FFN 的激活离群与低精度上溢。反向逐元素精确推导：
    d[β·tanh(z/β)]/dz = 1 - tanh²(z/β)，天然 ≤ 1，无需再叠加 clamp。
    参数命名与 SwiGLU 完全一致（Wg/Wu/Wd），可原地互换对比。
    """

    def __init__(self, dim: int, hidden_dim: int, rng: Optional[np.random.Generator] = None,
                 beta1: float = 4.0, beta2: float = 25.0) -> None:
        super().__init__()
        if beta1 <= 0 or beta2 <= 0:
            raise ValueError("SiTUGLU 的 beta1/beta2 必须为正")
        self.dim, self.hidden_dim = dim, hidden_dim
        self.beta1, self.beta2 = float(beta1), float(beta2)
        rng = rng or np.random.default_rng(0)
        self.Wg = Param(xavier_uniform((dim, hidden_dim), rng), "Wg")
        self.Wu = Param(xavier_uniform((dim, hidden_dim), rng), "Wu")
        self.Wd = Param(xavier_uniform((hidden_dim, dim), rng), "Wd")
        self._cache = None

    def local_parameters(self):
        return [("Wg", self.Wg), ("Wu", self.Wu), ("Wd", self.Wd)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        old_shape = x.shape
        x2 = x.reshape(-1, self.dim)
        g = np.tanh((x2 @ self.Wg.data) / self.beta1)
        u = np.tanh((x2 @ self.Wu.data) / self.beta2)
        gate = self.beta1 * g
        up = self.beta2 * u
        h = gate * up
        y = h @ self.Wd.data
        self._cache = (x2, old_shape, g, u, gate, up, h)
        return y.reshape(old_shape[:-1] + (self.dim,))

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x2, old_shape, g, u, gate, up, h = self._cache
        d2 = np.asarray(dout, dtype=np.float64).reshape(-1, self.dim)
        self.Wd.grad += h.T @ d2
        dh = d2 @ self.Wd.data.T
        dg_raw = (dh * up) * (1.0 - g * g)
        du_raw = (dh * gate) * (1.0 - u * u)
        self.Wg.grad += x2.T @ dg_raw
        self.Wu.grad += x2.T @ du_raw
        dx = dg_raw @ self.Wg.data.T + du_raw @ self.Wu.data.T
        return dx.reshape(old_shape)


class DepthAttention(Module):
    """Attention Residuals 的深度检索核（clean-room 借鉴 Kimi K3 §2.2 / AttnRes 思想，自研实现）。

    标准残差把全部历史压缩成单一状态 h_l（深度方向的 RNN 瓶颈）。这里改成对深度做注意力：
    每层持有一个可学习伪查询 w∈R^d，键=值=候选来源 {embedding, 前面各层输出}：
        φ(w, k) = exp(wᵀ RMSNorm(k))   （RMSNorm 无增益，仅归一尺度防大幅值层支配权重）
        α_i = softmax_i φ(w, k_i)，out = Σ_i α_i · k_i
    forward(sources) 接收长度 N 的来源列表，返回 (B,T,d) 聚合结果；backward 返回各来源的梯度列表。
    """

    def __init__(self, d_model: int, rng: Optional[np.random.Generator] = None,
                 init_std: float = 0.02, eps: float = 1e-5) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.d_model = int(d_model)
        self.eps = float(eps)
        self.w = Param(rng.normal(0.0, init_std, size=(self.d_model,)), "w")
        self._cache = None

    def local_parameters(self):
        return [("w", self.w)]

    def forward(self, sources: Sequence[np.ndarray]) -> np.ndarray:
        if not sources:
            raise ValueError("DepthAttention 至少需要一个来源")
        vals = [np.asarray(s, dtype=np.float64) for s in sources]
        V = np.stack(vals, axis=2)                      # (B,T,N,d)
        inv = 1.0 / np.sqrt(np.mean(V * V, axis=-1, keepdims=True) + self.eps)
        R = V * inv                                     # RMSNorm(k)，无增益
        logits = np.einsum("btnd,d->btn", R, self.w.data)
        logits = logits - logits.max(axis=-1, keepdims=True)
        e = np.exp(logits)
        A = e / e.sum(axis=-1, keepdims=True)
        out = np.einsum("btn,btnd->btd", A, V)
        self._cache = (V, R, inv, A)
        return out

    def backward(self, dout: np.ndarray) -> List[np.ndarray]:
        V, R, inv, A = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        dV = A[..., None] * dout[:, :, None, :]         # 值分支：d(out)/dV = α
        dA = np.einsum("btd,btnd->btn", dout, V)        # 权重分支：d(out)/dα = v
        dlog = A * (dA - np.sum(A * dA, axis=-1, keepdims=True))   # softmax 反向
        self.w.grad += np.einsum("btn,btnd->d", dlog, R)
        dR = dlog[..., None] * self.w.data
        # RMSNorm(x) 反向（无增益），与 nn.RMSNorm 同一公式
        dV = dV + inv * (dR - R * np.mean(dR * R, axis=-1, keepdims=True))
        n = dV.shape[2]
        return [dV[:, :, i, :] for i in range(n)]


class Conv1D(Module):
    """一维卷积（channels-last：输入 (N, L, C_in)，输出 (N, L_out, C_out)），显式反向。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size: int,
                 stride: int = 1, padding: int = 0, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        self.in_channels, self.out_channels = in_channels, out_channels
        self.kernel_size, self.stride, self.padding = int(kernel_size), int(stride), int(padding)
        rng = rng or np.random.default_rng(0)
        fan_in, fan_out = self.kernel_size * in_channels, self.kernel_size * out_channels
        limit = np.sqrt(6.0 / max(1, fan_in + fan_out))
        self.W = Param(rng.uniform(-limit, limit, size=(self.kernel_size, in_channels, out_channels)), "W")
        self.b = Param(np.zeros(out_channels), "b") if bias else None
        self._cache = None

    def local_parameters(self):
        out = [("W", self.W)]
        if self.b is not None:
            out.append(("b", self.b))
        return out

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        n, length, c = x.shape
        k, s, p = self.kernel_size, self.stride, self.padding
        if p > 0:
            x_pad = np.pad(x, ((0, 0), (p, p), (0, 0)))
        else:
            x_pad = x
        l_out = (length + 2 * p - k) // s + 1
        out = np.zeros((n, l_out, self.out_channels), dtype=np.float64)
        cols = []
        for ki in range(k):
            col = x_pad[:, ki: ki + (l_out - 1) * s + 1: s, :]
            cols.append(col)
            out += col @ self.W.data[ki]
        if self.b is not None:
            out += self.b.data
        self._cache = (x.shape, x_pad, cols, out)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, x_pad, cols, out = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        k, s, p = self.kernel_size, self.stride, self.padding
        if self.b is not None:
            self.b.grad += dout.sum(axis=(0, 1))
        dx_pad = np.zeros_like(x_pad)
        for ki in range(k):
            col = cols[ki]  # (N, L_out, C_in)
            self.W.grad[ki] += np.einsum("nlc,nlo->co", col, dout)
            dx_pad[:, ki: ki + (dout.shape[1] - 1) * s + 1: s, :] += dout @ self.W.data[ki].T
        if p > 0:
            return dx_pad[:, p:-p, :]
        return dx_pad


class Conv2D(Module):
    """二维卷积（channels-last：(N,H,W,C_in) -> (N,H_out,W_out,C_out)），显式反向。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        kh, kw = (kernel_size, kernel_size) if isinstance(kernel_size, int) else tuple(kernel_size)
        if isinstance(stride, int):
            stride = (stride, stride)
        if isinstance(padding, int):
            padding = (padding, padding)
        self.in_channels, self.out_channels = in_channels, out_channels
        self.kernel_size = (int(kh), int(kw))
        self.stride = (int(stride[0]), int(stride[1]))
        self.padding = (int(padding[0]), int(padding[1]))
        rng = rng or np.random.default_rng(0)
        fan_in = kh * kw * in_channels
        fan_out = kh * kw * out_channels
        limit = np.sqrt(6.0 / max(1, fan_in + fan_out))
        self.W = Param(rng.uniform(-limit, limit, size=(kh, kw, in_channels, out_channels)), "W")
        self.b = Param(np.zeros(out_channels), "b") if bias else None
        self._cache = None

    def local_parameters(self):
        out = [("W", self.W)]
        if self.b is not None:
            out.append(("b", self.b))
        return out

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        n, h, w, c = x.shape
        kh, kw = self.kernel_size
        sh, sw = self.stride
        ph, pw = self.padding
        if ph > 0 or pw > 0:
            x_pad = np.pad(x, ((0, 0), (ph, ph), (pw, pw), (0, 0)))
        else:
            x_pad = x
        hp = h + 2 * ph
        wp = w + 2 * pw
        h_out = (hp - kh) // sh + 1
        w_out = (wp - kw) // sw + 1
        out = np.zeros((n, h_out, w_out, self.out_channels), dtype=np.float64)
        cols = []
        for i in range(kh):
            for j in range(kw):
                col = x_pad[:, i: i + (h_out - 1) * sh + 1: sh,
                            j: j + (w_out - 1) * sw + 1: sw, :]
                cols.append(((i, j), col))
                out += col @ self.W.data[i, j]
        if self.b is not None:
            out += self.b.data
        self._cache = (x.shape, x_pad, cols, out)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, x_pad, cols, out = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        kh, kw = self.kernel_size
        sh, sw = self.stride
        ph, pw = self.padding
        h_out, w_out = dout.shape[1], dout.shape[2]
        if self.b is not None:
            self.b.grad += dout.sum(axis=(0, 1, 2))
        dx_pad = np.zeros_like(x_pad)
        for (i, j), col in cols:
            self.W.grad[i, j] += np.einsum("nhwc,nhwo->co", col, dout)
            dx_pad[:, i: i + (h_out - 1) * sh + 1: sh,
                   j: j + (w_out - 1) * sw + 1: sw, :] += dout @ self.W.data[i, j].T
        if ph > 0 or pw > 0:
            return dx_pad[:, ph:ph + x_shape[1], pw:pw + x_shape[2], :]
        return dx_pad


def _expand_nd(value, ndim: int, name: str) -> Tuple[int, ...]:
    if isinstance(value, (int, np.integer)):
        return tuple([int(value)] * ndim)
    vals = tuple(int(x) for x in value)
    if len(vals) != ndim:
        raise ValueError(f"{name} 长度应为 {ndim}，实际 {len(vals)}")
    return vals


class ConvND(Module):
    """N 维卷积（channels-last：(N,*spatial,C_in) -> (N,*out_spatial,C_out)），支持 1-6 维。

    支持逐维 kernel_size / stride / padding / dilation；前向用核位置显式累加，
    反向逐位归约 dx_pad 并累积 W/b 梯度，全部手写 NumPy，无 im2col 第三方依赖。
    """

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 ndim: int, stride=1, padding=0, dilation=1, bias: bool = True,
                 groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"ConvND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.in_channels, self.out_channels = int(in_channels), int(out_channels)
        self.groups = int(groups)
        if self.groups < 1:
            raise ValueError("groups 必须为正整数")
        if self.in_channels % self.groups != 0 or self.out_channels % self.groups != 0:
            raise ValueError(
                f"in_channels={self.in_channels} 与 out_channels={self.out_channels} "
                f"必须都能被 groups={self.groups} 整除")
        self.in_per_group = self.in_channels // self.groups
        self.out_per_group = self.out_channels // self.groups
        self.kernel_size = _expand_nd(kernel_size, ndim, "kernel_size")
        self.stride = _expand_nd(stride, ndim, "stride")
        self.padding = _expand_nd(padding, ndim, "padding")
        self.dilation = _expand_nd(dilation, ndim, "dilation")
        if any(v <= 0 for v in self.kernel_size + self.stride + self.dilation):
            raise ValueError("kernel_size/stride/dilation 必须为正整数")
        if any(v < 0 for v in self.padding):
            raise ValueError("padding 不能为负")
        rng = rng or np.random.default_rng(0)
        k_total = int(np.prod(self.kernel_size))
        fan_in, fan_out = k_total * self.in_per_group, k_total * self.out_per_group
        limit = np.sqrt(6.0 / max(1, fan_in + fan_out))
        w_shape = tuple(self.kernel_size) + (self.in_per_group, self.out_channels)
        self.W = Param(rng.uniform(-limit, limit, size=w_shape), "W")
        self.b = Param(np.zeros(self.out_channels), "b") if bias else None
        self._cache = None

    def local_parameters(self):
        out = [("W", self.W)]
        if self.b is not None:
            out.append(("b", self.b))
        return out

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(f"输入应为 (N,*{self.ndim}维空间,C)，实际形状 {x.shape}")
        if x.shape[-1] != self.in_channels:
            raise ValueError(f"输入通道应为 {self.in_channels}，实际 {x.shape[-1]}")
        n = x.shape[0]
        spatial = x.shape[1:-1]
        pad_width = [(0, 0)] + [(p, p) for p in self.padding] + [(0, 0)]
        if any(self.padding):
            x_pad = np.pad(x, pad_width)
        else:
            x_pad = x
        out_shape = []
        for s, k, st, d, p in zip(spatial, self.kernel_size, self.stride,
                                  self.dilation, self.padding):
            eff = d * (k - 1) + 1
            o = (s + 2 * p - eff) // st + 1
            if o <= 0:
                raise ValueError(
                    f"卷积输出尺寸非法：输入 {spatial}, kernel={self.kernel_size}, "
                    f"stride={self.stride}, padding={self.padding}, dilation={self.dilation}")
            out_shape.append(o)
        out = np.zeros((n, *out_shape, self.out_channels), dtype=np.float64)
        cols = []
        ranges = [range(k) for k in self.kernel_size]
        ig, og = self.in_per_group, self.out_per_group
        for idx in itertools.product(*ranges):
            sl = [slice(None)]
            for ax, i in enumerate(idx):
                start = i * self.dilation[ax]
                stop = start + (out_shape[ax] - 1) * self.stride[ax] + 1
                sl.append(slice(start, stop, self.stride[ax]))
            sl.append(slice(None))
            sl_t = tuple(sl)
            base_col = x_pad[sl_t]
            for g in range(self.groups):
                col = base_col[..., g * ig:(g + 1) * ig]
                out_ch = slice(g * og, (g + 1) * og)
                out_sl = (slice(None),) * (self.ndim + 1) + (out_ch,)
                out[out_sl] += col @ self.W.data[idx][:, out_ch]
                cols.append((g, idx, sl_t, col))
        if self.b is not None:
            out += self.b.data
        self._cache = (x.shape, x_pad.shape, cols, tuple(out_shape))
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, x_pad_shape, cols, _ = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        if self.b is not None:
            sum_axes = tuple(range(self.ndim + 1))
            self.b.grad += dout.sum(axis=sum_axes)
        dx_pad = np.zeros(x_pad_shape, dtype=np.float64)
        ig, og = self.in_per_group, self.out_per_group
        for g, idx, sl_t, col in cols:
            in_ch = slice(g * ig, (g + 1) * ig)
            out_ch = slice(g * og, (g + 1) * og)
            out_sl = (slice(None),) * (self.ndim + 1) + (out_ch,)
            ds_flat = dout[out_sl].reshape(-1, og)
            col_flat = col.reshape(-1, ig)
            self.W.grad[idx][:, out_ch] += col_flat.T @ ds_flat
            contrib = (ds_flat @ self.W.data[idx][:, out_ch].T).reshape(col.shape)
            dx_pad[sl_t][..., in_ch] += contrib
        unpad = [slice(None)]
        for p, s in zip(self.padding, x_shape[1:-1]):
            unpad.append(slice(p, p + s))
        unpad.append(slice(None))
        return dx_pad[tuple(unpad)]


class Conv3D(ConvND):
    """三维卷积（channels-last：(N,D,H,W,C)），等价于 ConvND(..., ndim=3)。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 groups: int = 1, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 3, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, groups=groups, rng=rng)


class Conv4D(ConvND):
    """四维卷积（channels-last：(N,*spatial4,C)）。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 groups: int = 1, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 4, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, groups=groups, rng=rng)


class Conv5D(ConvND):
    """五维卷积（channels-last：(N,*spatial5,C)）。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 groups: int = 1, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 5, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, groups=groups, rng=rng)


class Conv6D(ConvND):
    """六维卷积（channels-last：(N,*spatial6,C)）。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 groups: int = 1, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 6, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTransposeND(Module):
    """N 维转置卷积（反卷积），支持 1-6 维，channels-last，显式前向/反向。

    输入 (N,*in_spatial,C_in) -> 输出 (N,*out_spatial,C_out)；
    输出空间尺寸 out = (in-1)*stride - 2*padding + dilation*(kernel-1) + output_padding + 1。
    前向把输入按核位置散播到输出网格，反向逐核位置从 dout 收集 dx 并累积 dW。
    """

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 ndim: int, stride=1, padding=0, output_padding=0,
                 dilation=1, bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"ConvTransposeND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.in_channels, self.out_channels = int(in_channels), int(out_channels)
        self.groups = int(groups)
        if self.groups < 1:
            raise ValueError("groups 必须为正整数")
        if self.in_channels % self.groups != 0 or self.out_channels % self.groups != 0:
            raise ValueError(
                f"in_channels={self.in_channels} 与 out_channels={self.out_channels} "
                f"必须都能被 groups={self.groups} 整除")
        self.in_per_group = self.in_channels // self.groups
        self.out_per_group = self.out_channels // self.groups
        self.kernel_size = _expand_nd(kernel_size, ndim, "kernel_size")
        self.stride = _expand_nd(stride, ndim, "stride")
        self.padding = _expand_nd(padding, ndim, "padding")
        self.output_padding = _expand_nd(output_padding, ndim, "output_padding")
        self.dilation = _expand_nd(dilation, ndim, "dilation")
        if any(v <= 0 for v in self.kernel_size + self.stride + self.dilation):
            raise ValueError("kernel_size/stride/dilation 必须为正整数")
        if any(v < 0 for v in self.padding + self.output_padding):
            raise ValueError("padding/output_padding 不能为负")
        for op, st in zip(self.output_padding, self.stride):
            if op >= st:
                raise ValueError("output_padding 必须小于对应维度的 stride")
        rng = rng or np.random.default_rng(0)
        k_total = int(np.prod(self.kernel_size))
        fan_in, fan_out = k_total * self.in_per_group, k_total * self.out_per_group
        limit = np.sqrt(6.0 / max(1, fan_in + fan_out))
        w_shape = tuple(self.kernel_size) + (self.in_per_group, self.out_channels)
        self.W = Param(rng.uniform(-limit, limit, size=w_shape), "W")
        self.b = Param(np.zeros(self.out_channels), "b") if bias else None
        self._cache = None

    def local_parameters(self):
        out = [("W", self.W)]
        if self.b is not None:
            out.append(("b", self.b))
        return out

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(f"输入应为 (N,*{self.ndim}维空间,C)，实际形状 {x.shape}")
        if x.shape[-1] != self.in_channels:
            raise ValueError(f"输入通道应为 {self.in_channels}，实际 {x.shape[-1]}")
        in_spatial = x.shape[1:-1]
        out_shape = []
        for i, k, st, p, op, d in zip(in_spatial, self.kernel_size, self.stride,
                                     self.padding, self.output_padding, self.dilation):
            o = (i - 1) * st - 2 * p + d * (k - 1) + op + 1
            if o <= 0:
                raise ValueError(
                    f"转置卷积输出尺寸非法：输入 {in_spatial}, kernel={self.kernel_size}, "
                    f"stride={self.stride}, padding={self.padding}, "
                    f"output_padding={self.output_padding}, dilation={self.dilation}")
            out_shape.append(o)
        out_shape_t = tuple(out_shape)
        out = np.zeros((x.shape[0], *out_shape_t, self.out_channels), dtype=np.float64)
        entries = []
        ig, og = self.in_per_group, self.out_per_group
        for idx in itertools.product(*[range(k) for k in self.kernel_size]):
            in_slices = [slice(None)]
            out_slices = [slice(None)]
            for ax, ki in enumerate(idx):
                i_size = in_spatial[ax]
                o_size = out_shape_t[ax]
                st = self.stride[ax]
                start = ki * self.dilation[ax] - self.padding[ax]
                # 求使 0 <= start + i*st < o_size 的 i 区间
                i_min = max(0, int(np.ceil((-start) / st)) if start < 0 else 0)
                i_max = min(i_size, (o_size - 1 - start) // st + 1)
                if i_max <= i_min:
                    in_slices = None
                    break
                o_start = start + i_min * st
                o_stop = start + (i_max - 1) * st + 1
                in_slices.append(slice(i_min, i_max))
                out_slices.append(slice(o_start, o_stop, st))
            if in_slices is None:
                continue
            in_slices.append(slice(None))
            out_slices.append(slice(None))
            in_t, out_t = tuple(in_slices), tuple(out_slices)
            base_xs = x[in_t]
            base_out = out[out_t]
            for g in range(self.groups):
                xs = base_xs[..., g * ig:(g + 1) * ig]
                out_ch = slice(g * og, (g + 1) * og)
                base_out[..., out_ch] += xs @ self.W.data[idx][:, out_ch]
                entries.append((g, idx, in_t, out_t))
        if self.b is not None:
            out += self.b.data
        self._cache = (x, entries)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x, entries = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        if self.b is not None:
            sum_axes = tuple(range(self.ndim + 1))
            self.b.grad += dout.sum(axis=sum_axes)
        dx = np.zeros_like(x, dtype=np.float64)
        ig, og = self.in_per_group, self.out_per_group
        for g, idx, in_t, out_t in entries:
            in_ch = slice(g * ig, (g + 1) * ig)
            out_ch = slice(g * og, (g + 1) * og)
            xs = x[in_t][..., in_ch]
            ds = dout[out_t][..., out_ch]
            x_flat = xs.reshape(-1, ig)
            d_flat = ds.reshape(-1, og)
            self.W.grad[idx][:, out_ch] += x_flat.T @ d_flat
            dx[in_t][..., in_ch] += (d_flat @ self.W.data[idx][:, out_ch].T).reshape(xs.shape)
        return dx


class ConvTranspose1D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 1, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTranspose2D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 2, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTranspose3D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 3, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTranspose4D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 4, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTranspose5D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 5, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class ConvTranspose6D(ConvTransposeND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, output_padding=0, dilation=1,
                 bias: bool = True, groups: int = 1,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 6, stride=stride,
                         padding=padding, output_padding=output_padding,
                         dilation=dilation, bias=bias, groups=groups, rng=rng)


class UpsampleND(Module):
    """N 维最近邻上采样（1-6 维，channels-last），显式反向归约。"""

    def __init__(self, scale, ndim: int = 2) -> None:
        super().__init__()
        self.ndim = int(ndim)
        if self.ndim < 1 or self.ndim > 6:
            raise ValueError("UpsampleND 仅支持 1-6 维")
        self.scale = _expand_nd(scale, self.ndim, "scale")
        if any(s <= 0 for s in self.scale):
            raise ValueError("scale 必须为正整数")
        self._in_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(f"输入应为 (N,*{self.ndim}维空间,C)，实际形状 {x.shape}")
        self._in_shape = x.shape
        out = x
        for ax, s in enumerate(self.scale, start=1):
            out = np.repeat(out, s, axis=ax)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dout = np.asarray(dout, dtype=np.float64)
        for ax in range(self.ndim - 1, -1, -1):
            s = self.scale[ax]
            orig = self._in_shape[ax + 1]
            shape = dout.shape[:ax + 1] + (orig, s) + dout.shape[ax + 2:]
            dout = dout.reshape(shape).sum(axis=ax + 2)
        return dout


class MaxPool2D(Module):
    """二维最大池化（channels-last：(N,H,W,C)），显式反向。"""

    def __init__(self, kernel_size=2, stride=None) -> None:
        super().__init__()
        kh, kw = (kernel_size, kernel_size) if isinstance(kernel_size, int) else tuple(kernel_size)
        if stride is None:
            stride = (kh, kw)
        elif isinstance(stride, int):
            stride = (stride, stride)
        self.kernel_size = (int(kh), int(kw))
        self.stride = (int(stride[0]), int(stride[1]))
        self._cache = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        n, h, w, c = x.shape
        kh, kw = self.kernel_size
        sh, sw = self.stride
        h_out = (h - kh) // sh + 1
        w_out = (w - kw) // sw + 1
        patches = []
        for i in range(kh):
            for j in range(kw):
                patches.append(x[:, i: i + (h_out - 1) * sh + 1: sh,
                                 j: j + (w_out - 1) * sw + 1: sw, :])
        vals = np.stack(patches, axis=3)  # (N, H_out, W_out, kh*kw, C)
        k_total = kh * kw
        flat = vals.reshape(n, h_out, w_out, k_total, c)
        argmax = np.argmax(flat, axis=3)
        out = np.take_along_axis(flat, argmax[:, :, :, None, :], axis=3)[:, :, :, 0, :]
        self._cache = (x.shape, argmax, h_out, w_out)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, argmax, h_out, w_out = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        n, h, w, c = x_shape
        kh, kw = self.kernel_size
        sh, sw = self.stride
        dx = np.zeros(x_shape, dtype=np.float64)
        for i in range(kh):
            for j in range(kw):
                idx = i * kw + j
                mask = (argmax == idx)
                contrib = np.where(mask, dout, 0.0)
                dx[:, i: i + (h_out - 1) * sh + 1: sh,
                   j: j + (w_out - 1) * sw + 1: sw, :] += contrib
        return dx


class MaxPoolND(Module):
    """N 维最大池化（channels-last：(N,*spatial,C)），支持 1-6 维，显式反向。"""

    def __init__(self, kernel_size, stride=None, ndim: int = 2) -> None:
        super().__init__()
        self.ndim = int(ndim)
        if self.ndim < 1 or self.ndim > 6:
            raise ValueError("MaxPoolND 仅支持 1-6 维")
        if stride is None:
            stride = kernel_size
        self.kernel_size = _expand_nd(kernel_size, self.ndim, "kernel_size")
        self.stride = _expand_nd(stride, self.ndim, "stride")
        self._cache = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(f"输入应为 (N,*{self.ndim}维空间,C)，实际形状 {x.shape}")
        spatial = x.shape[1:-1]
        out_shape, slices = [], []
        for s, k, st in zip(spatial, self.kernel_size, self.stride):
            o = (s - k) // st + 1
            if o <= 0:
                raise ValueError(f"池化输出尺寸非法：输入 {spatial}, kernel={self.kernel_size}, stride={self.stride}")
            out_shape.append(o)
        patches = []
        for idx in itertools.product(*[range(k) for k in self.kernel_size]):
            sl = (slice(None),) + tuple(
                slice(i, i + (out_shape[ax] - 1) * self.stride[ax] + 1, self.stride[ax])
                for ax, i in enumerate(idx)) + (slice(None),)
            slices.append(sl)
            patches.append(x[sl])
        vals = np.stack(patches, axis=-2)  # (N,*out_shape,k_total,C)
        argmax = np.argmax(vals, axis=-2)
        out = np.take_along_axis(vals, argmax[..., None, :], axis=-2)[..., 0, :]
        self._cache = (x.shape, argmax, slices, out_shape, np.prod(self.kernel_size))
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, argmax, slices, out_shape, k_total = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        for pidx, sl in enumerate(slices):
            mask = (argmax == pidx)
            dx[sl] += np.where(mask, dout, 0.0)
        return dx


class AvgPoolND(Module):
    """N 维平均池化（channels-last：(N,*spatial,C)），支持 1-6 维，显式反向。"""

    def __init__(self, kernel_size, stride=None, ndim: int = 2) -> None:
        super().__init__()
        self.ndim = int(ndim)
        if self.ndim < 1 or self.ndim > 6:
            raise ValueError("AvgPoolND 仅支持 1-6 维")
        if stride is None:
            stride = kernel_size
        self.kernel_size = _expand_nd(kernel_size, self.ndim, "kernel_size")
        self.stride = _expand_nd(stride, self.ndim, "stride")
        self.k_total = int(np.prod(self.kernel_size))
        self._cache = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(f"输入应为 (N,*{self.ndim}维空间,C)，实际形状 {x.shape}")
        spatial = x.shape[1:-1]
        out_shape, slices = [], []
        for s, k, st in zip(spatial, self.kernel_size, self.stride):
            o = (s - k) // st + 1
            if o <= 0:
                raise ValueError(f"池化输出尺寸非法：输入 {spatial}, kernel={self.kernel_size}, stride={self.stride}")
            out_shape.append(o)
        out = np.zeros((x.shape[0], *out_shape, x.shape[-1]), dtype=np.float64)
        for idx in itertools.product(*[range(k) for k in self.kernel_size]):
            sl = (slice(None),) + tuple(
                slice(i, i + (out_shape[ax] - 1) * self.stride[ax] + 1, self.stride[ax])
                for ax, i in enumerate(idx)) + (slice(None),)
            slices.append(sl)
            out += x[sl]
        out /= float(self.k_total)
        self._cache = (x.shape, slices)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, slices = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        share = dout / float(self.k_total)
        for sl in slices:
            dx[sl] += share
        return dx


class BatchNorm(Module):
    """批量归一化（channels-last，最后一维为特征 C），训练/评估双模式，显式反向。"""

    def __init__(self, num_features: int, eps: float = 1e-5, momentum: float = 0.1) -> None:
        super().__init__()
        self.num_features = int(num_features)
        self.eps = float(eps)
        self.momentum = float(momentum)
        self.gamma = Param(np.ones(self.num_features), "gamma")
        self.beta = Param(np.zeros(self.num_features), "beta")
        self.running_mean = np.zeros(self.num_features, dtype=np.float64)
        self.running_var = np.ones(self.num_features, dtype=np.float64)
        self._cache = None

    def local_parameters(self):
        return [("gamma", self.gamma), ("beta", self.beta)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.shape[-1] != self.num_features:
            raise ValueError(f"最后一维应为 {self.num_features}，实际 {x.shape[-1]}")
        if self.training:
            reduce_axes = tuple(range(x.ndim - 1))
            mean = x.mean(axis=reduce_axes)
            var = ((x - mean) ** 2).mean(axis=reduce_axes)
            self.running_mean = (1.0 - self.momentum) * self.running_mean + self.momentum * mean
            self.running_var = (1.0 - self.momentum) * self.running_var + self.momentum * var
        else:
            mean, var = self.running_mean, self.running_var
        inv_std = 1.0 / np.sqrt(var + self.eps)
        xhat = (x - mean) * inv_std
        self._cache = (xhat, inv_std, tuple(range(x.ndim - 1)))
        return xhat * self.gamma.data + self.beta.data

    def backward(self, dout: np.ndarray) -> np.ndarray:
        xhat, inv_std, reduce_axes = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        c_axes = tuple(range(dout.ndim - 1))
        self.gamma.grad += np.sum(dout * xhat, axis=c_axes)
        self.beta.grad += np.sum(dout, axis=c_axes)
        dxhat = dout * self.gamma.data
        m = int(np.prod([xhat.shape[a] for a in range(xhat.ndim - 1)]))
        sum_dxhat = np.sum(dxhat, axis=c_axes, keepdims=True)
        sum_dxhat_xhat = np.sum(dxhat * xhat, axis=c_axes, keepdims=True)
        return inv_std * (dxhat - sum_dxhat / m - xhat * sum_dxhat_xhat / m)


class GroupNorm(Module):
    """分组归一化（channels-last：``(N, *spatial, C)``，1–6 维通用），显式反向。"""

    def __init__(self, num_groups: int, num_channels: int, eps: float = 1e-5,
                 affine: bool = True) -> None:
        super().__init__()
        self.num_groups = int(num_groups)
        self.num_channels = int(num_channels)
        self.eps = float(eps)
        if self.num_groups < 1:
            raise ValueError("num_groups 必须为正整数")
        if self.num_channels % self.num_groups != 0:
            raise ValueError(
                f"num_channels={self.num_channels} 必须能被 num_groups={self.num_groups} 整除")
        self.channels_per_group = self.num_channels // self.num_groups
        self.gamma = Param(np.ones(self.num_channels), "gamma") if affine else None
        self.beta = Param(np.zeros(self.num_channels), "beta") if affine else None
        self._cache = None

    def local_parameters(self):
        params = []
        if self.gamma is not None:
            params.append(("gamma", self.gamma))
        if self.beta is not None:
            params.append(("beta", self.beta))
        return params

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim < 2:
            raise ValueError(f"GroupNorm 输入至少需要 2 维，收到 {x.shape}")
        if x.shape[-1] != self.num_channels:
            raise ValueError(f"最后一维应为 {self.num_channels}，实际 {x.shape[-1]}")
        n = x.shape[0]
        g, cg = self.num_groups, self.channels_per_group
        flat = int(np.prod(x.shape[1:-1])) if x.ndim > 2 else 1
        xr = x.reshape(n, flat, g, cg)
        axes = (1, 3)
        mean = xr.mean(axis=axes, keepdims=True)
        var = ((xr - mean) ** 2).mean(axis=axes, keepdims=True)
        inv_std = 1.0 / np.sqrt(var + self.eps)
        xhat = (xr - mean) * inv_std
        if self.gamma is not None:
            gamma_r = self.gamma.data.reshape(1, 1, g, cg)
            beta_r = self.beta.data.reshape(1, 1, g, cg)
            out = xhat * gamma_r + beta_r
        else:
            out = xhat
        self._cache = (x.shape, xhat, inv_std)
        return out.reshape(x.shape)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, xhat, inv_std = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        n = x_shape[0]
        g, cg = self.num_groups, self.channels_per_group
        flat = int(np.prod(x_shape[1:-1])) if len(x_shape) > 2 else 1
        doutr = dout.reshape(n, flat, g, cg)
        if self.gamma is not None:
            gamma_r = self.gamma.data.reshape(1, 1, g, cg)
            self.gamma.grad += np.sum(doutr * xhat, axis=(0, 1)).reshape(-1)
            self.beta.grad += np.sum(doutr, axis=(0, 1)).reshape(-1)
            dxhat = doutr * gamma_r
        else:
            dxhat = doutr
        axes = (1, 3)
        m = flat * cg
        sum_dxhat = np.sum(dxhat, axis=axes, keepdims=True)
        sum_dxhat_xhat = np.sum(dxhat * xhat, axis=axes, keepdims=True)
        dxr = inv_std * (dxhat - sum_dxhat / m - xhat * sum_dxhat_xhat / m)
        return dxr.reshape(x_shape)


class InstanceNorm(GroupNorm):
    """实例归一化：等价于 ``num_groups == num_channels`` 的 GroupNorm。"""

    def __init__(self, num_channels: int, eps: float = 1e-5,
                 affine: bool = True) -> None:
        super().__init__(int(num_channels), int(num_channels), eps=eps, affine=affine)


class AdaptiveAvgPoolND(Module):
    """1–6 维自适应平均池化（channels-last），支持任意输出网格并显式反向。"""

    def __init__(self, output_size, ndim: int) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"AdaptiveAvgPoolND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.output_size = _expand_nd(output_size, ndim, "output_size")
        if any(v <= 0 for v in self.output_size):
            raise ValueError("output_size 必须为正整数")
        self._cache = None

    def _bins(self, in_spatial):
        bins = []
        for a in range(self.ndim):
            in_sz, out_sz = int(in_spatial[a]), self.output_size[a]
            axis_bins = []
            for i in range(out_sz):
                start = (i * in_sz) // out_sz
                end = ((i + 1) * in_sz + out_sz - 1) // out_sz
                if end <= start:
                    raise ValueError(f"自适应池化区间为空（输入 {in_sz}，输出 {out_sz}）")
                axis_bins.append((start, end))
            bins.append(axis_bins)
        return bins

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(
                f"x 形状需为 (N, {self.ndim} 个空间维, C)，收到 {x.shape}")
        in_spatial = x.shape[1:-1]
        bins = self._bins(in_spatial)
        out_shape = (x.shape[0], *self.output_size, x.shape[-1])
        out = np.zeros(out_shape, dtype=np.float64)
        entries = []
        spatial_axes = tuple(range(1, self.ndim + 1))
        for idx in itertools.product(*[range(o) for o in self.output_size]):
            in_sl = (slice(None),) + tuple(
                slice(bins[a][idx[a]][0], bins[a][idx[a]][1]) for a in range(self.ndim)
            ) + (slice(None),)
            out_sl = (slice(None),) + tuple(idx) + (slice(None),)
            out[out_sl] = x[in_sl].mean(axis=spatial_axes)
            entries.append((in_sl, tuple(idx)))
        self._cache = (x.shape, bins, entries)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, bins, entries = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        n, c = x_shape[0], x_shape[-1]
        for in_sl, idx in entries:
            out_sl = (slice(None),) + tuple(idx) + (slice(None),)
            area = 1
            for a in range(self.ndim):
                start, end = bins[a][idx[a]]
                area *= (end - start)
            share = dout[out_sl] / float(area)
            dx[in_sl] += share.reshape((n,) + (1,) * self.ndim + (c,))
        return dx


class AdaptiveMaxPoolND(Module):
    """1–6 维自适应最大池化（channels-last），显式反向；并列最大值均分梯度。"""

    def __init__(self, output_size, ndim: int) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"AdaptiveMaxPoolND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.output_size = _expand_nd(output_size, ndim, "output_size")
        if any(v <= 0 for v in self.output_size):
            raise ValueError("output_size 必须为正整数")
        self._cache = None

    def _bins(self, in_spatial):
        bins = []
        for a in range(self.ndim):
            in_sz, out_sz = int(in_spatial[a]), self.output_size[a]
            axis_bins = []
            for i in range(out_sz):
                start = (i * in_sz) // out_sz
                end = ((i + 1) * in_sz + out_sz - 1) // out_sz
                if end <= start:
                    raise ValueError(f"自适应池化区间为空（输入 {in_sz}，输出 {out_sz}）")
                axis_bins.append((start, end))
            bins.append(axis_bins)
        return bins

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2:
            raise ValueError(
                f"x 形状需为 (N, {self.ndim} 个空间维, C)，收到 {x.shape}")
        bins = self._bins(x.shape[1:-1])
        out = np.zeros((x.shape[0], *self.output_size, x.shape[-1]), dtype=np.float64)
        entries = []
        spatial_axes = tuple(range(1, self.ndim + 1))
        for idx in itertools.product(*[range(o) for o in self.output_size]):
            in_sl = (slice(None),) + tuple(
                slice(bins[a][idx[a]][0], bins[a][idx[a]][1]) for a in range(self.ndim)
            ) + (slice(None),)
            out_sl = (slice(None),) + tuple(idx) + (slice(None),)
            xb = x[in_sl]
            max_val = xb.max(axis=spatial_axes, keepdims=True)
            mask = (xb == max_val).astype(np.float64)
            count = mask.sum(axis=spatial_axes, keepdims=True)
            out[out_sl] = max_val.reshape(out[out_sl].shape)
            entries.append((in_sl, out_sl, mask / count))
        self._cache = (x.shape, entries)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, entries = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        n, c = x_shape[0], x_shape[-1]
        for in_sl, out_sl, mask in entries:
            share = dout[out_sl].reshape((n,) + (1,) * self.ndim + (c,))
            dx[in_sl] += share * mask
        return dx


class LSTM(Module):
    """多层序列 LSTM（batch-first，输入 (B,T,D_in)，输出 (B,T,H)），BPTT 显式反向。"""

    def __init__(self, input_dim: int, hidden_dim: int, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        self.input_dim, self.hidden_dim = int(input_dim), int(hidden_dim)
        rng = rng or np.random.default_rng(0)
        h = self.hidden_dim
        self.Wx = Param(xavier_uniform((self.input_dim, 4 * h), rng), "Wx")
        self.Wh = Param(xavier_uniform((h, 4 * h), rng), "Wh")
        self.b = Param(np.zeros(4 * h), "b")
        self._cache = None

    def local_parameters(self):
        return [("Wx", self.Wx), ("Wh", self.Wh), ("b", self.b)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim == 2:
            x = x[None, :, :]
        bsz, tlen, _ = x.shape
        h = self.hidden_dim
        h_prev = np.zeros((bsz, h), dtype=np.float64)
        c_prev = np.zeros((bsz, h), dtype=np.float64)
        ys = []
        steps = []
        for t in range(tlen):
            xt = x[:, t, :]
            gates = xt @ self.Wx.data + h_prev @ self.Wh.data + self.b.data
            i = 1.0 / (1.0 + np.exp(-gates[:, 0:h]))
            f = 1.0 / (1.0 + np.exp(-gates[:, h:2 * h]))
            g = np.tanh(gates[:, 2 * h:3 * h])
            o = 1.0 / (1.0 + np.exp(-gates[:, 3 * h:4 * h]))
            c = f * c_prev + i * g
            tc = np.tanh(c)
            h_new = o * tc
            ys.append(h_new)
            steps.append((xt, h_prev, c_prev, i, f, g, o, c, tc))
            h_prev, c_prev = h_new, c
        self._cache = (x.shape, steps)
        return np.stack(ys, axis=1)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        x_shape, steps = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        if dout.ndim == 2:
            dout = dout[None, :, :]
        bsz, tlen, _ = x_shape
        h = self.hidden_dim
        dx = np.zeros((bsz, tlen, self.input_dim), dtype=np.float64)
        dh_next = np.zeros((bsz, h), dtype=np.float64)
        dc_next = np.zeros((bsz, h), dtype=np.float64)
        for t in range(tlen - 1, -1, -1):
            xt, h_prev, c_prev, i, f, g, o, c, tc = steps[t]
            dh = dout[:, t, :] + dh_next
            do = dh * tc
            dc = dh * o * (1.0 - tc * tc) + dc_next
            di = dc * g
            dg = dc * i
            df = dc * c_prev
            dgates = np.concatenate([
                di * i * (1.0 - i),
                df * f * (1.0 - f),
                dg * (1.0 - g * g),
                do * o * (1.0 - o),
            ], axis=1)
            self.Wx.grad += xt.T @ dgates
            self.Wh.grad += h_prev.T @ dgates
            self.b.grad += dgates.sum(axis=0)
            dx[:, t, :] = dgates @ self.Wx.data.T
            dh_next = dgates @ self.Wh.data.T
            dc_next = f * dc
        return dx


class TransformerBlock(Module):
    """Pre-Norm Transformer 块：RMSNorm + 多头因果注意力 + 残差；RMSNorm + FFN + 残差。

    ffn_type：``swiglu``（默认，行为与旧版完全一致）或 ``situglu``（有界门控 FFN 变体）。
    forward_body/backward_body 是去掉外层残差加法的纯层函数 f_l，供 AttnRes 深度注意力模式使用。
    """

    def __init__(self, d_model: int, num_heads: int, ffn_dim: int,
                 rng: Optional[np.random.Generator] = None,
                 swiglu_limit: Optional[float] = None,
                 ffn_type: str = "swiglu", mixer_type: str = "attn") -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        if ffn_type not in ("swiglu", "situglu"):
            raise ValueError(f"未知 ffn_type: {ffn_type!r}（支持 swiglu/situglu）")
        if mixer_type not in ("attn", "gdn"):
            raise ValueError(f"未知 mixer_type: {mixer_type!r}（支持 attn/gdn）")
        self.d_model = d_model
        self.num_heads = num_heads
        self.ffn_dim = ffn_dim
        self.ffn_type = ffn_type
        self.mixer_type = mixer_type
        self.ln1 = RMSNorm(d_model)
        if mixer_type == "gdn":
            from .cleanroom_layers import GatedDeltaNet
            self.attn = GatedDeltaNet(d_model, num_heads, rng=rng)
        else:
            self.attn = MultiHeadAttention(d_model, num_heads, rng)
        self.ln2 = RMSNorm(d_model)
        if ffn_type == "situglu":
            self.ffn = SiTUGLU(d_model, ffn_dim, rng)
        else:
            self.ffn = SwiGLU(d_model, ffn_dim, rng, clamp_limit=swiglu_limit)
        self._modules = [self.ln1, self.attn, self.ln2, self.ffn]
        self._x = None
        self._body_cache = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._x = x
        h = x + self.attn.forward(self.ln1.forward(x))
        self._h = h
        return h + self.ffn.forward(self.ln2.forward(h))

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dout = np.asarray(dout, dtype=np.float64)
        dh = dout + self.ln2.backward(self.ffn.backward(dout))
        return dh + self.ln1.backward(self.attn.backward(dh))

    def forward_body(self, x: np.ndarray) -> np.ndarray:
        """AttnRes 模式：无外层残差加法的层函数 f_l(x)=attn+ffn（保留块内 attn→ffn 的局部残差）。"""
        x = np.asarray(x, dtype=np.float64)
        a = self.attn.forward(self.ln1.forward(x))
        mid = x + a
        f = self.ffn.forward(self.ln2.forward(mid))
        self._body_cache = (x, a, mid)
        return a + f

    def backward_body(self, dout: np.ndarray) -> np.ndarray:
        x, a, mid = self._body_cache
        dout = np.asarray(dout, dtype=np.float64)
        # out = a + ffn(ln2(mid))，mid = x + a：dmid 只来自 ffn 支路；a 同时直接进入 out 与 mid
        dmid = self.ln2.backward(self.ffn.backward(dout))
        da = dout + dmid
        return dmid + self.ln1.backward(self.attn.backward(da))


class TransformerLM(Module):
    """自研 Decoder-only Transformer 语言模型（Embedding + 位置嵌入 + TransformerBlock + LM Head）。

    * 默认权重共享（token embedding 与输出头共享）；
    * 支持超过 max_seq 的截断输入由调用方处理，前向要求 T <= max_seq；
    * 提供完整显式反向（含 embedding 梯度）、参数量统计与采样生成。
    """

    def __init__(self, vocab_size: int, d_model: int = 64, num_layers: int = 2,
                 num_heads: int = 4, ffn_dim: int = 160, max_seq: int = 128,
                 dropout: float = 0.0, tie_weights: bool = True,
                 rng: Optional[np.random.Generator] = None,
                 swiglu_limit: Optional[float] = None,
                 ffn_type: str = "swiglu", residual_mode: str = "standard",
                 mixer_type: str = "attn", use_engram: bool = False,
                 engram_slots: int = 97) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        if residual_mode not in ("standard", "attnres"):
            raise ValueError(f"未知 residual_mode: {residual_mode!r}（支持 standard/attnres）")
        self.vocab_size, self.d_model = int(vocab_size), int(d_model)
        self.num_layers, self.num_heads = int(num_layers), int(num_heads)
        self.ffn_dim, self.max_seq = int(ffn_dim), int(max_seq)
        self.tie_weights = bool(tie_weights)
        self.ffn_type, self.residual_mode = ffn_type, residual_mode
        self.mixer_type, self.use_engram = mixer_type, bool(use_engram)
        self.token_emb = Embedding(vocab_size, d_model, rng, std=0.02)
        self.pos_emb = Param(rng.normal(0.0, 0.02, size=(max_seq, d_model)), "pos_emb")
        self.blocks = [TransformerBlock(d_model, num_heads, ffn_dim, rng, swiglu_limit=swiglu_limit,
                                        ffn_type=ffn_type, mixer_type=mixer_type)
                       for _ in range(num_layers)]
        self.engram = None
        if self.use_engram:
            from .cleanroom_layers import EngramMemory
            self.engram = EngramMemory(d_model, n_slots=engram_slots, orders=(2, 3), heads=2, rng=rng)
        self.ln_f = RMSNorm(d_model)
        self.drop = Dropout(dropout, rng)
        self.head = None if tie_weights else Param(xavier_uniform((d_model, vocab_size), rng), "head")
        engram_mods = [self.engram] if self.engram is not None else []
        if residual_mode == "attnres":
            # 每层一个深度伪查询 + 末端一个输出聚合查询（自研收口：把全部来源再检索一次送 ln_f）
            self.depth_attn = [DepthAttention(d_model, rng) for _ in range(num_layers)]
            self.depth_out = DepthAttention(d_model, rng)
            self._modules = [self.token_emb, *self.blocks, *engram_mods, *self.depth_attn,
                             self.depth_out, self.ln_f, self.drop]
        else:
            self.depth_attn = []
            self.depth_out = None
            self._modules = [self.token_emb, *self.blocks, *engram_mods, self.ln_f, self.drop]
        self._cache = None

    def local_parameters(self):
        out = [("pos_emb", self.pos_emb)]
        if self.head is not None:
            out.append(("head", self.head))
        return out

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def forward(self, idx: np.ndarray) -> np.ndarray:
        idx = np.asarray(idx, dtype=np.int64)
        if idx.ndim != 2:
            raise ValueError("idx 形状应为 (batch, seq)")
        bsz, tlen = idx.shape
        if tlen > self.max_seq:
            raise ValueError(f"序列长度 {tlen} 超过 max_seq={self.max_seq}")
        tok = self.token_emb.forward(idx)
        pos = self.pos_emb.data[:tlen]
        x = self.drop.forward(tok + pos[None, :, :])
        if self.residual_mode == "attnres":
            # 深度注意力残差：来源列表 [embedding, f_1, ..., f_L]，每层先检索历史再计算层函数
            sources = [x]
            for blk, da in zip(self.blocks, self.depth_attn):
                xin = da.forward(sources)
                sources.append(blk.forward_body(xin))
            x_out = self.depth_out.forward(sources)
            if self.engram is not None:
                x_out = self.engram.forward(x_out, idx)
            h = self.ln_f.forward(x_out)
        else:
            for blk in self.blocks:
                x = blk.forward(x)
            if self.engram is not None:
                x = self.engram.forward(x, idx)
            h = self.ln_f.forward(x)
        if self.tie_weights:
            W = self.token_emb.W.data.T
        else:
            W = self.head.data
        logits = h @ W
        self._cache = (idx, tlen, h.shape, h)
        return logits

    def backward(self, dout: np.ndarray) -> None:
        idx, tlen, h_shape, h = self._cache
        dout = np.asarray(dout, dtype=np.float64).reshape(-1, self.vocab_size)
        h_flat = h.reshape(-1, self.d_model)
        if self.tie_weights:
            self.token_emb.W.grad += dout.T @ h_flat
            dh = dout @ self.token_emb.W.data
        else:
            self.head.grad += h_flat.T @ dout
            dh = dout @ self.head.data.T
        if self.residual_mode == "attnres":
            dhout = self.ln_f.backward(dh.reshape(h_shape))
            if self.engram is not None:
                dhout = self.engram.backward(dhout)
            dsrc = self.depth_out.backward(dhout)
            for i in range(self.num_layers - 1, -1, -1):
                dxin = self.blocks[i].backward_body(dsrc[i + 1])
                dprev = self.depth_attn[i].backward(dxin)
                for j in range(i + 1):
                    dsrc[j] = dsrc[j] + dprev[j]
            dx = dsrc[0]
        else:
            dx = self.ln_f.backward(dh.reshape(h_shape))
            if self.engram is not None:
                dx = self.engram.backward(dx)
            for blk in reversed(self.blocks):
                dx = blk.backward(dx)
        dx = self.drop.backward(dx)
        np.add.at(self.token_emb.W.grad, idx.reshape(-1), dx.reshape(-1, self.d_model))
        self.pos_emb.grad[:tlen] += dx.sum(axis=0)
        return None

    def generate(self, idx: np.ndarray, max_new_tokens: int = 16, temperature: float = 1.0,
                 top_k: Optional[int] = None, rng: Optional[np.random.Generator] = None) -> np.ndarray:
        """自回归采样生成；idx 为 (B,T) 或 (T,)，返回同维度结果。"""
        idx = np.asarray(idx, dtype=np.int64)
        squeeze = idx.ndim == 1
        if squeeze:
            idx = idx[None, :]
        rng = rng or np.random.default_rng(0)
        out = idx.copy()
        for _ in range(int(max_new_tokens)):
            x = out[:, -self.max_seq:]
            logits = self.forward(x)[:, -1, :]
            nxt = np.zeros(out.shape[0], dtype=np.int64)
            for b in range(out.shape[0]):
                row = logits[b].astype(np.float64, copy=True)
                if top_k is not None and top_k > 0 and top_k < row.shape[0]:
                    keep = np.argpartition(row, -top_k)[-top_k:]
                    mask = np.full(row.shape, True)
                    mask[keep] = False
                    row[mask] = -1e30
                if temperature <= 0:
                    nxt[b] = int(np.argmax(row))
                else:
                    row = row / float(temperature)
                    row -= row.max()
                    p = np.exp(row)
                    p /= p.sum()
                    nxt[b] = int(rng.choice(row.shape[0], p=p))
            out = np.concatenate([out, nxt[:, None]], axis=1)
        return out[0] if squeeze else out


class Sequential(Module):
    def __init__(self, *layers: Module) -> None:
        super().__init__()
        self._modules = list(layers)

    def forward(self, x: np.ndarray) -> np.ndarray:
        for layer in self._modules:
            x = layer.forward(x)
        return x

    def backward(self, dout: np.ndarray) -> np.ndarray:
        for layer in reversed(self._modules):
            dout = layer.backward(dout)
        return dout


def softmax_cross_entropy(logits: np.ndarray, targets: np.ndarray) -> Tuple[float, np.ndarray]:
    """稳定 softmax + 交叉熵，返回 (loss, dlogits)；targets 为整数类别索引。"""
    logits = np.asarray(logits, dtype=np.float64)
    targets = np.asarray(targets, dtype=np.int64)
    m = np.max(logits, axis=-1, keepdims=True)
    shifted = logits - m
    logsumexp = np.log(np.sum(np.exp(shifted), axis=-1, keepdims=True))
    log_probs = shifted - logsumexp
    flat_log_probs = log_probs.reshape(-1, log_probs.shape[-1])
    flat_targets = targets.reshape(-1)
    n = flat_targets.shape[0]
    loss = float(-np.sum(flat_log_probs[np.arange(n), flat_targets]) / n)
    probs = np.exp(log_probs)
    dlogits = probs.copy()
    dlogits.reshape(-1, logits.shape[-1])[np.arange(n), flat_targets] -= 1.0
    dlogits /= n
    return loss, dlogits


def mse_loss(pred: np.ndarray, target: np.ndarray) -> Tuple[float, np.ndarray]:
    """均方误差损失，返回 (loss, dpred)。"""
    pred = np.asarray(pred, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    diff = pred - target
    loss = float(np.mean(diff ** 2))
    dpred = 2.0 * diff / diff.size
    return loss, dpred


def clip_grad_norm(params: Iterable[Param], max_norm: float) -> float:
    params = list(params)
    total = float(np.sqrt(sum(float(np.sum(p.grad ** 2)) for p in params)))
    if total > max_norm and total > 0:
        scale = max_norm / total
        for p in params:
            p.grad *= scale
    return total


class Optimizer:
    def __init__(self, params: Iterable[Param], lr: float = 1e-3) -> None:
        self.params = [p for p in params]
        self.lr = float(lr)

    def zero_grad(self) -> None:
        for p in self.params:
            p.zero_grad()

    def step(self) -> None:
        raise NotImplementedError


def _collect_params(params) -> List[Param]:
    if isinstance(params, Module):
        return [p for _, p in params.parameters()]
    if isinstance(params, Param):
        return [params]
    out: List[Param] = []
    for item in params:
        if isinstance(item, Param):
            out.append(item)
        elif isinstance(item, Module):
            out.extend(p for _, p in item.parameters())
        else:
            raise TypeError(f"不支持的参数类型: {type(item)}")
    return out


class SGD(Optimizer):
    def __init__(self, params, lr: float = 1e-2, momentum: float = 0.0,
                 weight_decay: float = 0.0) -> None:
        super().__init__(_collect_params(params), lr)
        self.momentum = float(momentum)
        self.weight_decay = float(weight_decay)
        self._v = [np.zeros_like(p.data) for p in self.params]

    def step(self) -> None:
        for i, p in enumerate(self.params):
            g = p.grad + self.weight_decay * p.data
            self._v[i] = self.momentum * self._v[i] + g
            p.data -= self.lr * self._v[i]


class AdamW(Optimizer):
    def __init__(self, params, lr: float = 1e-3, betas: Tuple[float, float] = (0.9, 0.999),
                 eps: float = 1e-8, weight_decay: float = 0.01) -> None:
        super().__init__(_collect_params(params), lr)
        self.beta1, self.beta2 = betas
        self.eps = eps
        self.weight_decay = float(weight_decay)
        self._m = [np.zeros_like(p.data) for p in self.params]
        self._v = [np.zeros_like(p.data) for p in self.params]
        self._t = 0

    def step(self) -> None:
        self._t += 1
        b1, b2 = self.beta1, self.beta2
        bc1 = 1.0 - b1 ** self._t
        bc2 = 1.0 - b2 ** self._t
        for i, p in enumerate(self.params):
            g = p.grad
            self._m[i] = b1 * self._m[i] + (1.0 - b1) * g
            self._v[i] = b2 * self._v[i] + (1.0 - b2) * (g ** 2)
            mhat = self._m[i] / bc1
            vhat = self._v[i] / bc2
            p.data -= self.lr * (mhat / (np.sqrt(vhat) + self.eps) + self.weight_decay * p.data)


class CosineAnnealingLR:
    """余弦退火学习率调度器：按 step 更新 optimizer.lr。"""

    def __init__(self, optimizer: Optimizer, total_steps: int, min_lr: float = 0.0) -> None:
        if total_steps <= 0:
            raise ValueError("total_steps 必须大于 0")
        self.optimizer = optimizer
        self.total_steps = int(total_steps)
        self.min_lr = float(min_lr)
        self.base_lr = float(optimizer.lr)
        self.last_step = 0

    def lr_at(self, step: int) -> float:
        t = min(max(step, 0), self.total_steps)
        return self.min_lr + 0.5 * (self.base_lr - self.min_lr) * (
            1.0 + float(np.cos(np.pi * t / self.total_steps)))

    def step(self) -> float:
        self.last_step += 1
        lr = self.lr_at(self.last_step)
        self.optimizer.lr = lr
        return lr


def state_dict(model: Module) -> dict:
    """导出模块全部参数为 {名称: ndarray 副本}，用于检查点与混动后端权重转换。"""
    return {name: p.data.copy() for name, p in model.parameters()}


def load_state_dict(model: Module, state: dict, strict: bool = True) -> None:
    """加载参数字典到模块；strict=True 时名称与形状必须完全一致。"""
    current = dict(model.parameters())
    missing = [n for n in current if n not in state]
    unexpected = [n for n in state if n not in current]
    if strict and (missing or unexpected):
        raise ValueError(f"state_dict 不匹配: missing={missing}, unexpected={unexpected}")
    for name, p in current.items():
        if name not in state:
            continue
        arr = np.asarray(state[name], dtype=np.float64)
        if arr.shape != p.data.shape:
            if strict:
                raise ValueError(f"参数 {name} 形状不匹配: checkpoint={arr.shape}, model={p.data.shape}")
            continue
        p.data[...] = arr


def save_checkpoint(path: str, model: Module, metadata: Optional[dict] = None) -> str:
    """保存模型参数与 JSON 元信息到压缩 .npz 检查点。"""
    arrays = {f"param::{name}": p.data for name, p in model.parameters()}
    meta = dict(metadata or {})
    meta.setdefault("format", "amika-selfmodel-npz-v1")
    meta.setdefault("param_count", len(arrays))
    meta.setdefault("element_count", int(sum(p.data.size for _, p in model.parameters())))
    arrays["meta::json"] = np.array(json.dumps(meta, ensure_ascii=False))
    np.savez_compressed(path, **arrays)
    return str(path)


def load_checkpoint(path: str, model: Optional[Module] = None, strict: bool = True) -> Tuple[dict, dict]:
    """读取 .npz 检查点，返回 (参数字典, 元信息)；传入 model 时同时载入参数。"""
    state, meta = {}, {}
    with np.load(path, allow_pickle=False) as z:
        for key in z.files:
            if key.startswith("param::"):
                state[key[len("param::"):]] = z[key].copy()
            elif key == "meta::json":
                try:
                    meta = json.loads(str(z[key].item()))
                except Exception:
                    meta = {}
    if model is not None:
        load_state_dict(model, state, strict=strict)
    return state, meta


def _unbroadcast(grad, shape: Tuple[int, ...]):
    """把广播后的梯度归约回目标形状。"""
    grad = np.asarray(grad, dtype=np.float64)
    while grad.ndim > len(shape):
        grad = grad.sum(axis=0)
    for axis, dim in enumerate(shape):
        if dim == 1 and grad.shape[axis] != 1:
            grad = grad.sum(axis=axis, keepdims=True)
    return grad.reshape(shape)


def _matmul_grads(a, b, g):
    """计算 C = A @ B 对 A、B 的梯度，兼容 1D/2D/批量维度。"""
    if a.ndim == 1 and b.ndim == 1:
        return g * b, g * a
    if a.ndim >= 2 and b.ndim == 1:
        ga = np.multiply.outer(g, b)
        gb = np.tensordot(a, g, axes=(list(range(a.ndim - 1)), list(range(g.ndim))))
        return _unbroadcast(ga, a.shape), gb
    if a.ndim == 1 and b.ndim >= 2:
        ga = np.matmul(b, g)
        gb = np.multiply.outer(a, g)
        return ga, _unbroadcast(gb, b.shape)
    ga = np.matmul(g, np.swapaxes(b, -1, -2))
    gb = np.matmul(np.swapaxes(a, -1, -2), g)
    return _unbroadcast(ga, a.shape), _unbroadcast(gb, b.shape)


class Tensor:
    """``ndarray`` 之上的轻量自动微分封装。

    裸 ``ndarray`` 与 ``Tensor`` 两种用法并存：
      * 追求零开销时直接用 ``nn.Linear`` 等层的显式 forward/backward 和 ndarray；
      * 需要像框架一样组合运算时，用 Tensor 的 + - * / @、exp/log/tanh、reshape、
        transpose、sum/mean、索引等，调用 ``.backward()`` 自动累积梯度。
    """

    __array_priority__ = 1000

    def __init__(self, data, requires_grad: bool = False, dtype=np.float64,
                 _parents: Sequence["Tensor"] = (), _backward=None, _op: str = "",
                 _copy: bool = True) -> None:
        if isinstance(data, Tensor):
            data = data.data
        arr = np.asarray(data)
        if dtype is not None and arr.dtype != np.dtype(dtype):
            arr = arr.astype(dtype)
        elif _copy:
            arr = arr.copy()
        self.data = arr
        self.grad = None
        self.requires_grad = bool(requires_grad)
        self._parents = tuple(_parents)
        self._backward = _backward
        self._op = _op

    @classmethod
    def _wrap(cls, data, parents=(), backward=None, op: str = "") -> "Tensor":
        t = cls.__new__(cls)
        t.data = np.asarray(data, dtype=np.float64)
        t.grad = None
        t._parents = tuple(parents)
        t._backward = backward
        t._op = op
        t.requires_grad = any(p.requires_grad for p in t._parents)
        return t

    # ---- 元信息 ----
    @property
    def shape(self) -> Tuple[int, ...]:
        return self.data.shape

    @property
    def ndim(self) -> int:
        return self.data.ndim

    @property
    def dtype(self):
        return self.data.dtype

    @property
    def size(self) -> int:
        return self.data.size

    @property
    def T(self) -> "Tensor":
        return self.transpose()

    def __len__(self) -> int:
        return len(self.data)

    def __repr__(self) -> str:
        return f"Tensor({self.data!r}, requires_grad={self.requires_grad})"

    def __array__(self, dtype=None):
        return self.data if dtype is None else self.data.astype(dtype)

    def item(self) -> float:
        return float(self.data.item())

    def numpy(self, copy: bool = False):
        return self.data.copy() if copy else self.data

    def detach(self) -> "Tensor":
        return Tensor._wrap(self.data, _backward=None)

    def zero_grad(self) -> None:
        self.grad = None

    # ---- 反向传播 ----
    @staticmethod
    def _accumulate(parent: "Tensor", g) -> None:
        if not parent.requires_grad:
            return
        g = np.asarray(g, dtype=np.float64)
        parent.grad = g.copy() if parent.grad is None else parent.grad + g

    def backward(self, grad=None) -> None:
        if not self.requires_grad:
            raise RuntimeError("Tensor 不参与求导（requires_grad=False）")
        if grad is None:
            g0 = np.ones_like(self.data)
        elif isinstance(grad, Tensor):
            g0 = grad.data
        else:
            g0 = np.asarray(grad, dtype=np.float64)
        topo: List["Tensor"] = []
        visited = set()

        def build(t: "Tensor") -> None:
            tid = id(t)
            if tid in visited:
                return
            visited.add(tid)
            for p in t._parents:
                build(p)
            topo.append(t)

        build(self)
        self.grad = g0.copy() if self.grad is None else self.grad + g0
        for t in reversed(topo):
            if t._backward is not None and t.grad is not None:
                t._backward(t.grad)

    # ---- 基础运算 ----
    def __add__(self, other):
        o = as_tensor(other)
        return Tensor._wrap(self.data + o.data, (self, o), lambda g: (
            self._accumulate(self, g), self._accumulate(o, _unbroadcast(g, o.shape))))

    def __radd__(self, other):
        return self.__add__(other)

    def __sub__(self, other):
        o = as_tensor(other)
        return Tensor._wrap(self.data - o.data, (self, o), lambda g: (
            self._accumulate(self, g), self._accumulate(o, -_unbroadcast(g, o.shape))))

    def __rsub__(self, other):
        return as_tensor(other).__sub__(self)

    def __mul__(self, other):
        o = as_tensor(other)
        return Tensor._wrap(self.data * o.data, (self, o), lambda g: (
            self._accumulate(self, g * o.data),
            self._accumulate(o, _unbroadcast(g * self.data, o.shape))))

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        o = as_tensor(other)
        return Tensor._wrap(self.data / o.data, (self, o), lambda g: (
            self._accumulate(self, g / o.data),
            self._accumulate(o, _unbroadcast(-g * self.data / (o.data ** 2), o.shape))))

    def __rtruediv__(self, other):
        return as_tensor(other).__truediv__(self)

    def __pow__(self, exponent):
        if isinstance(exponent, Tensor):
            o = exponent
            out = self.data ** o.data
            log_self = np.log(np.abs(self.data) + 1e-300)
            return Tensor._wrap(out, (self, o), lambda g: (
                self._accumulate(self, _unbroadcast(g * o.data * (self.data ** (o.data - 1.0)), self.shape)),
                self._accumulate(o, _unbroadcast(g * out * log_self, o.shape))))
        p = float(exponent)
        return Tensor._wrap(self.data ** p, (self,),
                            lambda g: self._accumulate(self, g * p * (self.data ** (p - 1.0))))

    def __neg__(self):
        return Tensor._wrap(-self.data, (self,), lambda g: self._accumulate(self, -g))

    def __matmul__(self, other):
        o = as_tensor(other)
        out = np.matmul(self.data, o.data)

        def bw(g):
            ga, gb = _matmul_grads(self.data, o.data, g)
            self._accumulate(self, ga)
            self._accumulate(o, gb)

        return Tensor._wrap(out, (self, o), bw)

    def __rmatmul__(self, other):
        return as_tensor(other).__matmul__(self)

    # ---- 索引与形状 ----
    def __getitem__(self, key):
        out = self.data[key]

        def bw(g):
            dx = np.zeros_like(self.data)
            np.add.at(dx, key, g)
            self._accumulate(self, dx)

        return Tensor._wrap(out, (self,), bw)

    def reshape(self, *shape) -> "Tensor":
        if len(shape) == 1 and isinstance(shape[0], (tuple, list)):
            shape = tuple(shape[0])
        old_shape = self.shape
        return Tensor._wrap(self.data.reshape(shape), (self,),
                            lambda g: self._accumulate(self, g.reshape(old_shape)))

    def transpose(self, *axes) -> "Tensor":
        if not axes:
            axes = tuple(range(self.ndim - 1, -1, -1))
        elif len(axes) == 1 and isinstance(axes[0], (tuple, list)):
            axes = tuple(axes[0])
        inv = tuple(int(i) for i in np.argsort(axes))
        return Tensor._wrap(self.data.transpose(axes), (self,),
                            lambda g: self._accumulate(self, g.transpose(inv)))

    def sum(self, axis=None, keepdims: bool = False) -> "Tensor":
        out = self.data.sum(axis=axis, keepdims=keepdims)

        def bw(g):
            if axis is None:
                self._accumulate(self, g * np.ones_like(self.data))
                return
            axes = axis if isinstance(axis, tuple) else (axis,)
            axes = tuple(a % self.ndim for a in axes)
            gg = g
            if not keepdims:
                for a in sorted(axes):
                    gg = np.expand_dims(gg, a)
            self._accumulate(self, np.broadcast_to(gg, self.shape).copy())

        return Tensor._wrap(out, (self,), bw)

    def mean(self, axis=None, keepdims: bool = False) -> "Tensor":
        out = self.data.mean(axis=axis, keepdims=keepdims)
        if axis is None:
            count = self.data.size
        else:
            axes = axis if isinstance(axis, tuple) else (axis,)
            count = 1
            for a in axes:
                count *= self.data.shape[a % self.ndim]

        def bw(g):
            if axis is None:
                self._accumulate(self, g * np.ones_like(self.data) / count)
                return
            axes = tuple(a % self.ndim for a in (axis if isinstance(axis, tuple) else (axis,)))
            gg = g
            if not keepdims:
                for a in sorted(axes):
                    gg = np.expand_dims(gg, a)
            self._accumulate(self, np.broadcast_to(gg, self.shape).copy() / count)

        return Tensor._wrap(out, (self,), bw)

    # ---- 逐元素函数 ----
    def exp(self) -> "Tensor":
        out = np.exp(self.data)
        return Tensor._wrap(out, (self,), lambda g: self._accumulate(self, g * out))

    def log(self) -> "Tensor":
        return Tensor._wrap(np.log(self.data), (self,),
                            lambda g: self._accumulate(self, g / self.data))

    def tanh(self) -> "Tensor":
        out = np.tanh(self.data)
        return Tensor._wrap(out, (self,), lambda g: self._accumulate(self, g * (1.0 - out * out)))

    def relu(self) -> "Tensor":
        return Tensor._wrap(np.maximum(self.data, 0.0), (self,),
                            lambda g: self._accumulate(self, g * (self.data > 0.0)))

    # ---- 与 NumPy ufunc 的互操作 ----
    def __array_ufunc__(self, ufunc, method, *inputs, **kwargs):
        if method != "__call__" or kwargs.get("out") is not None:
            return NotImplemented
        inp = [x if isinstance(x, Tensor) else as_tensor(x) for x in inputs]
        if ufunc is np.add and len(inp) == 2:
            return inp[0] + inp[1]
        if ufunc is np.subtract and len(inp) == 2:
            return inp[0] - inp[1]
        if ufunc is np.multiply and len(inp) == 2:
            return inp[0] * inp[1]
        if ufunc is np.true_divide and len(inp) == 2:
            return inp[0] / inp[1]
        if ufunc is np.matmul and len(inp) == 2:
            return inp[0] @ inp[1]
        if ufunc is np.negative and len(inp) == 1:
            return -inp[0]
        if ufunc is np.exp and len(inp) == 1:
            return inp[0].exp()
        if ufunc is np.log and len(inp) == 1:
            return inp[0].log()
        if ufunc is np.tanh and len(inp) == 1:
            return inp[0].tanh()
        return NotImplemented


def as_tensor(x, requires_grad: bool = False, dtype=np.float64) -> Tensor:
    if isinstance(x, Tensor):
        if dtype is not None and x.dtype != np.dtype(dtype):
            return Tensor(x.data, requires_grad=x.requires_grad or requires_grad, dtype=dtype)
        if requires_grad and not x.requires_grad:
            x.requires_grad = True
        return x
    return Tensor(x, requires_grad=requires_grad, dtype=dtype)


__all__ = [
    "Param", "Module", "Linear", "ReLU", "GELU", "Softmax", "LayerNorm", "RMSNorm",
    "Dropout", "Embedding", "CausalSelfAttention", "MultiHeadAttention", "SwiGLU", "SiTUGLU",
    "DepthAttention",
    "Conv1D", "Conv2D", "ConvND", "Conv3D", "Conv4D", "Conv5D", "Conv6D",
    "ConvTransposeND", "ConvTranspose1D", "ConvTranspose2D", "ConvTranspose3D",
    "ConvTranspose4D", "ConvTranspose5D", "ConvTranspose6D", "UpsampleND",
    "MaxPool2D", "MaxPoolND", "AvgPoolND", "BatchNorm", "GroupNorm", "InstanceNorm",
    "AdaptiveAvgPoolND", "AdaptiveMaxPoolND", "LSTM",
    "TransformerBlock", "TransformerLM",
    "Sequential", "softmax_cross_entropy", "mse_loss",
    "clip_grad_norm", "Optimizer", "SGD", "AdamW", "CosineAnnealingLR",
    "xavier_uniform", "xavier_normal", "he_normal", "causal_mask", "Tensor", "as_tensor",
    "state_dict", "load_state_dict", "save_checkpoint", "load_checkpoint",
]