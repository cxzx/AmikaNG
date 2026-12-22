"""Amika 自研视觉主干与分类器（纯 NumPy，1–6 维，显式反向）。

* ``VisionBackboneND``：stem（ConvND → Norm → 激活）+ 多阶段
  ``ResidualBlockND`` 或 ``ConvNeXtBlockND``，阶段之间自动下采样；
* ``VisionClassifierND``：主干 → 全局自适应平均池化 → LayerNorm →
  线性分类头，直接输出类别 logits。

两个类都可直接用于现有 ``AdamW`` / 梯度裁剪 / 检查点与混动后端流程。
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

from .nn import (Module, Linear, LayerNorm, GroupNorm, ConvND,
                 Sequential, AdaptiveAvgPoolND, GELU, ReLU)
from .blocks import ResidualBlockND, ConvNeXtBlockND


def _make_norm(channels: int, norm: str):
    if norm == "group":
        g = min(8, int(channels))
        while g > 1 and channels % g != 0:
            g -= 1
        return GroupNorm(max(1, g), channels)
    if norm == "layer":
        return LayerNorm(channels)
    if norm in ("none", None):
        return None
    raise ValueError(f"未知 norm: {norm!r}（支持 group/layer/none）")


def _make_act(name: str):
    if name == "gelu":
        return GELU()
    if name == "relu":
        return ReLU()
    if name in ("none", None):
        return None
    raise ValueError(f"未知 activation: {name!r}（支持 gelu/relu/none）")


class VisionBackboneND(Module):
    """1–6 维视觉特征主干，返回最后一阶段的特征图。"""

    def __init__(self, in_channels: int, channels: Sequence[int], ndim: int = 2,
                 block: str = "residual", blocks_per_stage=1, kernel_size=3,
                 expansion: int = 4, norm: str = "group",
                 activation: str = "gelu",
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"VisionBackboneND 仅支持 1-6 维（当前 ndim={ndim}）")
        channels = tuple(int(c) for c in channels)
        if not channels or any(c <= 0 for c in channels):
            raise ValueError("channels 必须是非空正整数序列")
        if block not in ("residual", "convnext"):
            raise ValueError("block 仅支持 'residual' 或 'convnext'")
        self.ndim = ndim
        self.in_channels = int(in_channels)
        self.channels = channels
        self.block = block
        self.norm_kind = norm
        self.activation_name = activation
        self.kernel_size = int(kernel_size)
        self.expansion = int(expansion)
        n_stages = len(channels)
        if isinstance(blocks_per_stage, (int, np.integer)):
            counts = (int(blocks_per_stage),) * n_stages
        else:
            counts = tuple(int(b) for b in blocks_per_stage)
            if len(counts) != n_stages:
                raise ValueError("blocks_per_stage 长度需与 channels 一致")
        if any(b < 1 for b in counts):
            raise ValueError("每个阶段至少需要 1 个 block")
        self.blocks_per_stage = counts
        rng = rng or np.random.default_rng(0)

        stem_conv = ConvND(self.in_channels, channels[0], 3, ndim, stride=1,
                           padding=1, bias=True, rng=rng)
        stem_layers = [stem_conv]
        stem_norm = _make_norm(channels[0], norm)
        if stem_norm is not None:
            stem_layers.append(stem_norm)
        stem_act = _make_act(activation)
        if stem_act is not None:
            stem_layers.append(stem_act)
        self.stem = Sequential(*stem_layers)

        self.stages = []
        prev = channels[0]
        for si, ch in enumerate(channels):
            layers = []
            if si > 0:
                if block == "residual":
                    layers.append(ResidualBlockND(
                        prev, ch, ndim=ndim, kernel_size=kernel_size,
                        stride=2, padding=int(kernel_size) // 2,
                        norm=norm, activation=activation, rng=rng))
                else:
                    layers.append(ConvND(prev, ch, 2, ndim, stride=2, padding=0,
                                         bias=True, rng=rng))
                    layers.append(ConvNeXtBlockND(
                        ch, ndim=ndim, kernel_size=kernel_size,
                        expansion=expansion, rng=rng))
                start = 1
            else:
                start = 0
            for _ in range(start, counts[si]):
                if block == "residual":
                    layers.append(ResidualBlockND(
                        ch, ch, ndim=ndim, kernel_size=kernel_size,
                        stride=1, padding=int(kernel_size) // 2,
                        norm=norm, activation=activation, rng=rng))
                else:
                    layers.append(ConvNeXtBlockND(
                        ch, ndim=ndim, kernel_size=kernel_size,
                        expansion=expansion, rng=rng))
            prev = ch
            self.stages.append(Sequential(*layers))
        self._modules = [self.stem, *self.stages]

    @property
    def out_channels(self) -> int:
        return self.channels[-1]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2 or x.shape[-1] != self.in_channels:
            raise ValueError(
                f"x 形状需为 (N, {self.ndim} 个空间维, {self.in_channels})，收到 {x.shape}")
        for stage in [self.stem, *self.stages]:
            x = stage.forward(x)
        return x

    def backward(self, dout: np.ndarray) -> np.ndarray:
        d = np.asarray(dout, dtype=np.float64)
        for stage in reversed(self.stages):
            d = stage.backward(d)
        return self.stem.backward(d)

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def config_dict(self) -> dict:
        return {
            "in_channels": self.in_channels, "channels": list(self.channels),
            "ndim": self.ndim, "block": self.block,
            "blocks_per_stage": list(self.blocks_per_stage),
            "kernel_size": self.kernel_size, "expansion": self.expansion,
            "norm": self.norm_kind, "activation": self.activation_name,
        }

    def describe(self) -> dict:
        return {
            "type": "VisionBackboneND",
            "ndim": self.ndim,
            "in_channels": self.in_channels,
            "channels": list(self.channels),
            "block": self.block,
            "blocks_per_stage": list(self.blocks_per_stage),
            "parameters": self.num_parameters(),
        }


class VisionClassifierND(Module):
    """1–6 维视觉分类器：主干 + 全局自适应平均池化 + LayerNorm + 线性头。"""

    def __init__(self, in_channels: int, num_classes: int,
                 channels: Sequence[int] = (16, 32), ndim: int = 2,
                 block: str = "residual", blocks_per_stage=1, kernel_size=3,
                 expansion: int = 4, norm: str = "group",
                 activation: str = "gelu",
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        num_classes = int(num_classes)
        if num_classes < 1:
            raise ValueError("num_classes 必须为正整数")
        rng = rng or np.random.default_rng(0)
        self.ndim = int(ndim)
        self.num_classes = num_classes
        self.backbone = VisionBackboneND(
            in_channels, channels, ndim=ndim, block=block,
            blocks_per_stage=blocks_per_stage, kernel_size=kernel_size,
            expansion=expansion, norm=norm, activation=activation, rng=rng)
        feat = self.backbone.out_channels
        self.pool = AdaptiveAvgPoolND(1, ndim=self.ndim)
        self.norm = LayerNorm(feat)
        self.head = Linear(feat, num_classes, rng=rng)
        self._modules = [self.backbone, self.pool, self.norm, self.head]

    def forward(self, x: np.ndarray) -> np.ndarray:
        feat = self.backbone.forward(x)
        pooled = self.pool.forward(feat)
        n, c = pooled.shape[0], pooled.shape[-1]
        h = self.norm.forward(pooled.reshape(n, c))
        return self.head.forward(h)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        feat_shape = None
        # 通过池化缓存恢复特征图形状
        try:
            feat_shape = self.pool._cache[0]
        except Exception as exc:  # pragma: no cover - 防御性检查
            raise RuntimeError("forward 尚未调用") from exc
        dout = np.asarray(dout, dtype=np.float64)
        if dout.shape != (feat_shape[0], self.num_classes):
            raise ValueError(
                f"dout 形状需为 {(feat_shape[0], self.num_classes)}，收到 {dout.shape}")
        dh = self.head.backward(dout)
        dpooled = self.norm.backward(dh)
        n, c = dpooled.shape[0], dpooled.shape[-1]
        dpooled = dpooled.reshape((n,) + (1,) * self.ndim + (c,))
        dfeat = self.pool.backward(dpooled)
        return self.backbone.backward(dfeat)

    def predict(self, x: np.ndarray) -> np.ndarray:
        """返回预测类别索引，形状 (N,)。"""
        logits = self.forward(x)
        return np.argmax(logits, axis=-1).astype(np.int64)

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def config_dict(self) -> dict:
        info = self.backbone.config_dict()
        info["num_classes"] = self.num_classes
        return info

    def describe(self) -> dict:
        info = self.backbone.describe()
        info.update({"type": "VisionClassifierND",
                     "num_classes": self.num_classes,
                     "parameters": self.num_parameters()})
        return info