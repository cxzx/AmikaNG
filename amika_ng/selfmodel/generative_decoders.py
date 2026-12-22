"""Amika 自研图像/视频生成解码器：视觉 token -> 特征图 / 多帧图像，显式反向。

* Upsample2D：最近邻 2D 上采样，显式反向归约；
* Sigmoid：输出 [0,1] 激活；
* ImageDecoder：视觉 token (B,N,D) -> (B,H,W,C_out)；
* VideoDecoder：视频 token (B,F*N,D) -> (B,F,H,W,C_out)，帧间共享解码权重。

可直接把多模态 Transformer 的视觉 token 或生成头输出解码为图像特征/帧序列，
配合 ``media.save_png`` 可保存 PNG；全部手写 NumPy，无外部依赖。
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from . import nn


class Upsample2D(nn.Module):
    """最近邻二维上采样 (B,H,W,C) -> (B,H*s,W*s,C)。"""

    def __init__(self, scale: int = 2) -> None:
        super().__init__()
        self.scale = int(scale)
        self._in_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._in_shape = x.shape
        return np.repeat(np.repeat(x, self.scale, axis=1), self.scale, axis=2)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        b, h, w, c = self._in_shape
        s = self.scale
        d = np.asarray(dout, dtype=np.float64).reshape(b, h, s, w, s, c)
        return d.sum(axis=(2, 4))


class Sigmoid(nn.Module):
    """逐元素 Sigmoid 激活，缓存输出用于反向。"""

    def __init__(self) -> None:
        super().__init__()
        self._out = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        out = 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))
        self._out = out
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        return np.asarray(dout, dtype=np.float64) * self._out * (1.0 - self._out)


class ImageDecoder(nn.Module):
    """视觉 token 序列解码为图像特征图。

    tokens: (B, H_p*W_p, D) -> reshape (B,H_p,W_p,D) -> Upsample2D ->
    Conv2D(D, hidden, k=3,p=1) -> GELU -> Conv2D(hidden, C_out, k=3,p=1) -> Sigmoid。
    """

    def __init__(self, d_model: int, grid_size: Tuple[int, int], out_channels: int = 3,
                 hidden_dim: Optional[int] = None, scale: int = 2,
                 output_activation: str = "sigmoid",
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.d_model = int(d_model)
        self.grid_size = (int(grid_size[0]), int(grid_size[1]))
        self.out_channels = int(out_channels)
        self.hidden_dim = int(hidden_dim or max(d_model, out_channels))
        self.scale = int(scale)
        self.output_activation = output_activation
        if output_activation not in ("sigmoid", "linear"):
            raise ValueError("output_activation 仅支持 'sigmoid' 或 'linear'")
        self.up = Upsample2D(self.scale)
        self.conv1 = nn.Conv2D(d_model, self.hidden_dim, kernel_size=3, stride=1,
                               padding=1, rng=rng)
        self.act = nn.GELU()
        self.conv2 = nn.Conv2D(self.hidden_dim, self.out_channels, kernel_size=3, stride=1,
                               padding=1, rng=rng)
        self.out_act = Sigmoid() if output_activation == "sigmoid" else None
        self._modules = [self.up, self.conv1, self.act, self.conv2]
        if self.out_act is not None:
            self._modules.append(self.out_act)
        self._n_tokens = self.grid_size[0] * self.grid_size[1]

    def forward(self, tokens: np.ndarray) -> np.ndarray:
        tokens = np.asarray(tokens, dtype=np.float64)
        if tokens.ndim != 3 or tokens.shape[1] != self._n_tokens:
            raise ValueError(f"tokens 形状应为 (B,{self._n_tokens},D)，实际 {tokens.shape}")
        b = tokens.shape[0]
        grid = tokens.reshape(b, self.grid_size[0], self.grid_size[1], self.d_model)
        h = self.up.forward(grid)
        h = self.act.forward(self.conv1.forward(h))
        h = self.conv2.forward(h)
        if self.out_act is not None:
            h = self.out_act.forward(h)
        return h

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dh = np.asarray(dout, dtype=np.float64)
        if self.out_act is not None:
            dh = self.out_act.backward(dh)
        dh = self.conv1.backward(self.act.backward(self.conv2.backward(dh)))
        dgrid = self.up.backward(dh)
        return dgrid.reshape(dgrid.shape[0], self._n_tokens, self.d_model)

    def decode_image(self, tokens: np.ndarray, to_uint8: bool = True) -> np.ndarray:
        out = self.forward(tokens)
        if not to_uint8:
            return out
        arr = out
        if self.output_activation == "linear":
            arr = 1.0 / (1.0 + np.exp(-np.clip(arr, -60.0, 60.0)))
        return np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)


class VideoDecoder(nn.Module):
    """视频 token 序列解码为多帧图像：帧间共享同一个 ImageDecoder。"""

    def __init__(self, d_model: int, grid_size: Tuple[int, int], frame_patches: int,
                 out_channels: int = 3, hidden_dim: Optional[int] = None, scale: int = 2,
                 output_activation: str = "sigmoid",
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        self.d_model = int(d_model)
        self.grid_size = (int(grid_size[0]), int(grid_size[1]))
        self.frame_patches = int(frame_patches)
        if self.frame_patches != self.grid_size[0] * self.grid_size[1]:
            raise ValueError("frame_patches 必须等于 grid_size[0]*grid_size[1]")
        self.frame_decoder = ImageDecoder(
            d_model=d_model, grid_size=self.grid_size, out_channels=out_channels,
            hidden_dim=hidden_dim, scale=scale, output_activation=output_activation, rng=rng,
        )
        self._modules = [self.frame_decoder]
        self._batch_frames = None

    def forward(self, tokens: np.ndarray) -> np.ndarray:
        tokens = np.asarray(tokens, dtype=np.float64)
        if tokens.ndim != 3 or tokens.shape[1] % self.frame_patches != 0:
            raise ValueError("视频 tokens 形状应为 (B,F*N,D)")
        b, total, d = tokens.shape
        frames = total // self.frame_patches
        self._batch_frames = (b, frames)
        flat = tokens.reshape(b * frames, self.frame_patches, d)
        out = self.frame_decoder.forward(flat)
        h, w, c = out.shape[1], out.shape[2], out.shape[3]
        return out.reshape(b, frames, h, w, c)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        b, frames = self._batch_frames
        dout = np.asarray(dout, dtype=np.float64)
        flat = dout.reshape(b * frames, dout.shape[2], dout.shape[3], dout.shape[4])
        dtokens = self.frame_decoder.backward(flat)
        return dtokens.reshape(b, frames * self.frame_patches, self.d_model)

    def decode_video(self, tokens: np.ndarray, to_uint8: bool = True) -> np.ndarray:
        out = self.forward(tokens)
        if not to_uint8:
            return out
        arr = out
        if self.frame_decoder.output_activation == "linear":
            arr = 1.0 / (1.0 + np.exp(-np.clip(arr, -60.0, 60.0)))
        return np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)


class AudioUpsample1D(nn.Module):
    """最近邻一维上采样 (B,N,D) -> (B,N*scale,D)，显式反向归约。"""

    def __init__(self, scale: int = 4) -> None:
        super().__init__()
        self.scale = int(scale)
        self._in_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._in_shape = x.shape
        return np.repeat(x, self.scale, axis=1)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        b, n, d = self._in_shape
        dout = np.asarray(dout, dtype=np.float64).reshape(b, n, self.scale, d)
        return dout.sum(axis=2)


class AudioDecoder(nn.Module):
    """音频 token 序列解码为 log-mel 特征图。

    tokens: (B,N,D) -> AudioUpsample1D(scale) -> (B,N*scale,D) ->
    Conv1D(D, hidden, k=3,p=1) -> GELU -> Conv1D(hidden, out_channels, k=3,p=1)。
    """

    def __init__(self, d_model: int, out_channels: int = 64,
                 hidden_dim: Optional[int] = None, scale: int = 4,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.d_model = int(d_model)
        self.out_channels = int(out_channels)
        self.hidden_dim = int(hidden_dim or max(d_model, out_channels))
        self.scale = int(scale)
        self.up = AudioUpsample1D(self.scale)
        self.conv1 = nn.Conv1D(d_model, self.hidden_dim, kernel_size=3, stride=1,
                               padding=1, rng=rng)
        self.act = nn.GELU()
        self.conv2 = nn.Conv1D(self.hidden_dim, self.out_channels, kernel_size=3,
                               stride=1, padding=1, rng=rng)
        self._modules = [self.up, self.conv1, self.act, self.conv2]

    def forward(self, tokens: np.ndarray) -> np.ndarray:
        tokens = np.asarray(tokens, dtype=np.float64)
        if tokens.ndim != 3 or tokens.shape[2] != self.d_model:
            raise ValueError(f"tokens 形状应为 (B,N,{self.d_model})，实际 {tokens.shape}")
        h = self.up.forward(tokens)
        h = self.act.forward(self.conv1.forward(h))
        return self.conv2.forward(h)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dh = self.conv1.backward(self.act.backward(self.conv2.backward(dout)))
        return self.up.backward(dh)

    def decode_mel(self, tokens: np.ndarray) -> np.ndarray:
        return self.forward(tokens)


__all__ = ["Upsample2D", "Sigmoid", "ImageDecoder", "VideoDecoder",
           "AudioUpsample1D", "AudioDecoder"]