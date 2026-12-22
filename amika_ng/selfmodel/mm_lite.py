"""AmikaNG 多模态轻量投影路径（clean-room 自研）。

借鉴公开思想（只学概念、不复制不引用任何第三方源码）：
- encoder-free 统一投影：图像 patch / 原始音频 chunk 直接经单个线性投影进入 LLM 嵌入空间，
  取代独立重编码器（Gemma 4 12B Unified 概念，arXiv:2607.02770）；
- pixel-unshuffle 邻域重排降采样后再投影，减少视觉 token（DeepSeek-ViT 概念，V4.1 报告）；
- 视觉 token 档位预算：按预算自适应池化到候选网格档（Gemma 4 token tiers 概念）；
- 2D 坐标位置嵌入保持空间感知（Gemma 4 概念）。

全部为手写 NumPy 前向/反向；以 nn.Module 形式注册参数，可被现有多模态训练器优化。
默认不启用，multimodal_core 以 encoder_free=True 选用。
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from . import nn
from .model import _rmsnorm, _rmsnorm_backward


def pixel_unshuffle(x: np.ndarray, u: int) -> np.ndarray:
    """(B,H,W,C) -> (B,H/u,W/u,C*u*u)；通道序为块内行主序。"""
    b, h, w, c = x.shape
    if h % u or w % u:
        raise ValueError("pixel_unshuffle 要求 H/W 能被 u 整除")
    x = x.reshape(b, h // u, u, w // u, u, c)
    x = x.transpose(0, 1, 3, 2, 4, 5)
    return x.reshape(b, h // u, w // u, c * u * u)


def pixel_shuffle(x: np.ndarray, u: int) -> np.ndarray:
    """pixel_unshuffle 的逆操作（用于自检）。"""
    b, hh, ww, cu = x.shape
    c = cu // (u * u)
    x = x.reshape(b, hh, ww, u, u, c)
    x = x.transpose(0, 1, 3, 2, 4, 5)
    return x.reshape(b, hh * u, ww * u, c)


def pool_grid(x: np.ndarray, gh: int, gw: int) -> np.ndarray:
    """自适应平均池化到 (gh,gw) 网格（整数分块，末块可不足）。"""
    b, h, w, c = x.shape
    ys = np.linspace(0, h, gh + 1).astype(int)
    xs = np.linspace(0, w, gw + 1).astype(int)
    out = np.empty((b, gh, gw, c), dtype=x.dtype)
    for i in range(gh):
        for j in range(gw):
            out[:, i, j, :] = x[:, ys[i]:ys[i + 1], xs[j]:xs[j + 1], :].mean(axis=(1, 2))
    return out


def pool_grid_backward(dout: np.ndarray, shape: Tuple[int, int, int, int],
                       gh: int, gw: int) -> np.ndarray:
    b, h, w, c = shape
    ys = np.linspace(0, h, gh + 1).astype(int)
    xs = np.linspace(0, w, gw + 1).astype(int)
    dx = np.zeros(shape, dtype=dout.dtype)
    for i in range(gh):
        for j in range(gw):
            n = (ys[i + 1] - ys[i]) * (xs[j + 1] - xs[j])
            dx[:, ys[i]:ys[i + 1], xs[j]:xs[j + 1], :] += dout[:, i, j, :][:, None, None, :] / n
    return dx


def choose_grid(hh: int, ww: int, budget: int) -> Tuple[int, int]:
    """从全网格逐次减半，选满足 token 预算的最大档。"""
    gh, gw = hh, ww
    while gh * gw > budget and (gh > 1 or gw > 1):
        if gh >= gw and gh > 1:
            gh = max(1, gh // 2)
        elif gw > 1:
            gw = max(1, gw // 2)
        else:
            break
    return gh, gw


class PatchProjectorVision(nn.Module):
    """unshuffle -> 档位池化 -> 单线性投影 -> 2D 坐标位置嵌入 -> RMSNorm。"""

    def __init__(self, in_channels: int, d_model: int, *, unshuffle: int = 2,
                 max_tokens: int = 64, max_grid: int = 64,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.in_channels, self.d_model = int(in_channels), int(d_model)
        self.u, self.max_tokens, self.max_grid = int(unshuffle), int(max_tokens), int(max_grid)
        din = in_channels * self.u * self.u
        self.W = nn.Param(rng.normal(0, 0.02, (din, d_model)), "proj_W")
        self.b = nn.Param(np.zeros(d_model), "proj_b")
        self.row_emb = nn.Param(rng.normal(0, 0.02, (max_grid, d_model)), "row_emb")
        self.col_emb = nn.Param(rng.normal(0, 0.02, (max_grid, d_model)), "col_emb")
        self.ln_g = nn.Param(np.ones(d_model), "ln_g")
        self._modules = []
        self._cache = None

    def local_parameters(self):
        return [("proj_W", self.W), ("proj_b", self.b), ("row_emb", self.row_emb),
                ("col_emb", self.col_emb), ("ln_g", self.ln_g)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        b, h, w, c = x.shape
        xu = pixel_unshuffle(x, self.u)
        hh, ww = xu.shape[1], xu.shape[2]
        gh, gw = choose_grid(hh, ww, self.max_tokens)
        xp = pool_grid(xu, gh, gw) if (gh, gw) != (hh, ww) else xu
        n = gh * gw
        flat = xp.reshape(b, n, -1)
        z = flat @ self.W.data + self.b.data
        coord = (self.row_emb.data[:gh][:, None, :]
                 + self.col_emb.data[:gw][None, :, :]).reshape(1, n, self.d_model)
        z = z + coord
        out, ln_c = _rmsnorm(z, self.ln_g.data, 1e-5)
        self._cache = (x.shape, xu.shape, (gh, gw), flat, ln_c)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        shape, ushape, (gh, gw), flat, ln_c = self._cache
        dz, dln = _rmsnorm_backward(np.asarray(dout, dtype=np.float64), ln_c)
        self.ln_g.grad += dln
        dcoord = dz.sum(axis=0).reshape(gh, gw, self.d_model)
        self.row_emb.grad[:gh] += dcoord.sum(axis=1)
        self.col_emb.grad[:gw] += dcoord.sum(axis=0)
        dflat = dz @ self.W.data.T
        self.W.grad += flat.reshape(-1, flat.shape[-1]).T @ dz.reshape(-1, self.d_model)
        self.b.grad += dz.sum(axis=(0, 1))
        dxp = dflat.reshape(shape[0], gh, gw, -1)
        dxu = pool_grid_backward(dxp, ushape, gh, gw) if (gh, gw) != (ushape[1], ushape[2]) else dxp
        return pixel_shuffle(dxu, self.u)


class ChunkProjectorAudio(nn.Module):
    """原始波形按固定 chunk（默认 640 采样=40ms@16k）切块 -> 单线性投影（无卷积编码器）。"""

    def __init__(self, in_channels: int, d_model: int, *, chunk: int = 640,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.in_channels, self.d_model, self.chunk = int(in_channels), int(d_model), int(chunk)
        din = chunk * in_channels
        self.W = nn.Param(rng.normal(0, 0.02, (din, d_model)), "proj_W")
        self.b = nn.Param(np.zeros(d_model), "proj_b")
        self._modules = []
        self._cache = None

    def local_parameters(self):
        return [("proj_W", self.W), ("proj_b", self.b)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        b, t, c = x.shape
        n = t // self.chunk
        if n == 0:
            raise ValueError("音频长度不足一个 chunk")
        xc = x[:, :n * self.chunk, :].reshape(b, n, self.chunk * c)
        out = xc @ self.W.data + self.b.data
        self._cache = (x.shape, n, xc)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        shape, n, xc = self._cache
        dout = np.asarray(dout, dtype=np.float64)
        self.W.grad += xc.reshape(-1, xc.shape[-1]).T @ dout.reshape(-1, self.d_model)
        self.b.grad += dout.sum(axis=(0, 1))
        dxc = dout @ self.W.data.T
        dx = np.zeros(shape, dtype=np.float64)
        dx[:, :n * self.chunk, :] = dxc.reshape(shape[0], n * self.chunk, shape[2])
        return dx