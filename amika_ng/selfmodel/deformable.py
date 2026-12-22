"""Amika 自研可变形 N 维卷积（1–6 维，纯 NumPy，显式前向/反向）。

每个输出位置、每个卷积核采样点都带有 ``ndim`` 个可学习偏移。前向使用
零边界多线性采样（双线性/三线性/…/6 线性），反向同时给出：

* 输入特征图梯度 ``dx``；
* 偏移量梯度 ``offset_grad``（或由 ``backward_with_offset_grad`` 返回）；
* 权重 ``W.grad`` 与偏置 ``b.grad``。

输入采用 channels-last：``(N, *spatial, Cin)``；偏移形状为
``(N, *out_spatial, ndim * prod(kernel_size))``，偏移按卷积核位置优先、
维度次之的顺序排列。
"""
from __future__ import annotations

import itertools
from typing import Optional, Tuple

import numpy as np

from .nn import Module, Param


def _expand_nd(value, ndim: int, name: str) -> Tuple[int, ...]:
    if isinstance(value, (int, np.integer)):
        out = (int(value),) * ndim
    else:
        out = tuple(int(v) for v in value)
        if len(out) != ndim:
            raise ValueError(f"{name} 需要 {ndim} 维参数，收到 {value!r}")
    return out


class DeformableConvND(Module):
    """1–6 维可变形卷积，支持多线性采样与完整显式反向。"""

    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 ndim: int, stride=1, padding=0, dilation=1,
                 bias: bool = True, rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"DeformableConvND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.in_channels = int(in_channels)
        self.out_channels = int(out_channels)
        self.kernel_size = _expand_nd(kernel_size, ndim, "kernel_size")
        self.stride = _expand_nd(stride, ndim, "stride")
        self.padding = _expand_nd(padding, ndim, "padding")
        self.dilation = _expand_nd(dilation, ndim, "dilation")
        if any(v <= 0 for v in self.kernel_size + self.stride + self.dilation):
            raise ValueError("kernel_size/stride/dilation 必须为正整数")
        if any(v < 0 for v in self.padding):
            raise ValueError("padding 不能为负")
        self.k_total = int(np.prod(self.kernel_size))
        self.offset_dim = self.k_total * ndim
        rng = rng or np.random.default_rng(0)
        fan_in = self.k_total * self.in_channels
        fan_out = self.k_total * self.out_channels
        lim = np.sqrt(6.0 / max(1, fan_in + fan_out))
        self.W = Param(rng.uniform(-lim, lim, size=(
            *self.kernel_size, self.in_channels, self.out_channels)), "W")
        self.b = Param(np.zeros(self.out_channels), "b") if bias else None
        self.offset_grad = np.zeros(1)
        self._cache = None

    def local_parameters(self):
        params = [("W", self.W)]
        if self.b is not None:
            params.append(("b", self.b))
        return params

    def forward(self, x: np.ndarray, offsets: Optional[np.ndarray] = None) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        d = self.ndim
        if x.ndim != d + 2 or x.shape[-1] != self.in_channels:
            raise ValueError(
                f"x 形状需为 (N, {d} 个空间维, {self.in_channels})，收到 {x.shape}")
        n = x.shape[0]
        spatial = x.shape[1:-1]
        out_spatial = tuple(
            (spatial[a] + 2 * self.padding[a]
             - self.dilation[a] * (self.kernel_size[a] - 1) - 1)
            // self.stride[a] + 1
            for a in range(d)
        )
        if any(v <= 0 for v in out_spatial):
            raise ValueError(f"卷积核大于输入特征图，输出尺寸非法: {out_spatial}")
        grid = (n, *out_spatial)
        if offsets is None:
            offsets = np.zeros((*grid, self.offset_dim), dtype=np.float64)
        offsets = np.asarray(offsets, dtype=np.float64)
        expected = (*grid, self.offset_dim)
        if offsets.shape != expected:
            raise ValueError(f"offsets 形状需为 {expected}，收到 {offsets.shape}")

        n_idx = np.broadcast_to(np.arange(n).reshape((n,) + (1,) * d), grid)

        base_axes = []
        for a in range(d):
            shape = [1] * (d + 1)
            shape[a + 1] = out_spatial[a]
            arr = (np.arange(out_spatial[a], dtype=np.float64) * self.stride[a]
                   - self.padding[a]).reshape(shape)
            base_axes.append(arr)

        out = np.zeros((*grid, self.out_channels), dtype=np.float64)
        entries = []
        kernel_iter = list(itertools.product(*[range(k) for k in self.kernel_size]))
        for k, kidx in enumerate(kernel_iter):
            pos = []
            for a in range(d):
                p = (base_axes[a] + kidx[a] * self.dilation[a]
                     + offsets[..., k * d + a])
                pos.append(np.broadcast_to(p, grid))
            floors = [np.floor(p).astype(np.int64) for p in pos]
            fracs = [p - fl for p, fl in zip(pos, floors)]
            corners = []
            sample = np.zeros((*grid, self.in_channels), dtype=np.float64)
            for bits in itertools.product((0, 1), repeat=d):
                coords = []
                valid = np.ones(grid, dtype=bool)
                weight = np.ones(grid, dtype=np.float64)
                for a, bit in enumerate(bits):
                    c = floors[a] + bit
                    coords.append(np.clip(c, 0, spatial[a] - 1))
                    valid &= (c >= 0) & (c < spatial[a])
                    weight = weight * (fracs[a] if bit else (1.0 - fracs[a]))
                vals = x[(n_idx, *coords)]
                vals = np.where(valid[..., None], vals, 0.0)
                sample += weight[..., None] * vals
                corners.append(dict(bits=bits, coords=coords, valid=valid,
                                    weight=weight, vals=vals))
            out += sample @ self.W.data[kidx]
            entries.append(dict(k=k, kidx=kidx, fracs=fracs,
                                corners=corners, sample=sample))
        if self.b is not None:
            out += self.b.data
        self._cache = (x.shape, entries, grid)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        x_shape, entries, grid = self._cache
        d = self.ndim
        if dout.shape != (*grid, self.out_channels):
            raise ValueError(
                f"dout 形状需为 {(*grid, self.out_channels)}，收到 {dout.shape}")
        dout = np.asarray(dout, dtype=np.float64)
        if self.b is not None:
            self.b.grad += dout.sum(axis=tuple(range(d + 1)))
        n = x_shape[0]
        n_idx = np.broadcast_to(np.arange(n).reshape((n,) + (1,) * d), grid)
        dx = np.zeros(x_shape, dtype=np.float64)
        doffset = np.zeros((*grid, self.offset_dim), dtype=np.float64)
        dout_flat = dout.reshape(-1, self.out_channels)
        for e in entries:
            kidx = e["kidx"]
            sample = e["sample"]
            s_flat = sample.reshape(-1, self.in_channels)
            self.W.grad[kidx] += s_flat.T @ dout_flat
            sample_grad = (dout_flat @ self.W.data[kidx].T).reshape(sample.shape)

            for c in e["corners"]:
                valid = c["valid"]
                if np.any(valid):
                    idx_tuple = (n_idx[valid],) + tuple(
                        c["coords"][a][valid] for a in range(d))
                    grad_vals = (sample_grad * c["weight"][..., None])[valid]
                    np.add.at(dx, idx_tuple, grad_vals)

            fracs = e["fracs"]
            for a in range(d):
                dpos = np.zeros(grid, dtype=np.float64)
                for c in e["corners"]:
                    dw = np.ones(grid, dtype=np.float64)
                    for b, bit in enumerate(c["bits"]):
                        if b == a:
                            continue
                        dw *= fracs[b] if bit else (1.0 - fracs[b])
                    if not c["bits"][a]:
                        dw = -dw
                    sgv = np.sum(sample_grad * c["vals"], axis=-1)
                    dpos += sgv * dw
                doffset[..., e["k"] * d + a] += dpos
        self.offset_grad = doffset
        return dx

    def backward_with_offset_grad(self, dout: np.ndarray):
        """返回 ``(dx, doffsets)``，便于显式训练偏移量。"""
        dx = self.backward(dout)
        return dx, self.offset_grad.copy()


class DeformableConv1D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 1, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)


class DeformableConv2D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size=3,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 2, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)


class DeformableConv3D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 3, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)


class DeformableConv4D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 4, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)


class DeformableConv5D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 5, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)


class DeformableConv6D(DeformableConvND):
    def __init__(self, in_channels: int, out_channels: int, kernel_size,
                 stride=1, padding=0, dilation=1, bias: bool = True,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__(in_channels, out_channels, kernel_size, 6, stride=stride,
                         padding=padding, dilation=dilation, bias=bias, rng=rng)