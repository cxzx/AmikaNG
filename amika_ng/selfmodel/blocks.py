"""Amika 自研视觉主干基础模块（纯 NumPy，显式反向）。

提供可组合、支持 1–6 维的残差卷积块与 ConvNeXt 块：

* ``ResidualBlockND``：ConvND → Norm → 激活 → ConvND → Norm，带恒等或
  1x1 投影 shortcut；
* ``ConvNeXtBlockND``：深度卷积 → LayerNorm → 1x1 升维 → GELU → 1x1 降维，
  带可学习 layer-scale 缩放残差。

两者都实现 ``forward`` / ``backward``，可作为 ``Sequential`` 或自定义主干
网络的基本单元，并参与现有 ``Module.parameters()`` / 优化器 / 检查点流程。
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from .nn import (Module, Param, ConvND, GroupNorm, LayerNorm, GELU, ReLU)


def _expand_nd(value, ndim: int, name: str) -> Tuple[int, ...]:
    if isinstance(value, (int, np.integer)):
        out = (int(value),) * ndim
    else:
        out = tuple(int(v) for v in value)
        if len(out) != ndim:
            raise ValueError(f"{name} 需要 {ndim} 维参数，收到 {value!r}")
    return out


def _default_group_count(num_channels: int, requested: Optional[int]) -> int:
    if requested is not None:
        requested = int(requested)
        if requested < 1 or num_channels % requested != 0:
            raise ValueError(
                f"norm_groups={requested} 必须为正整数且整除 channels={num_channels}")
        return requested
    g = min(8, int(num_channels))
    while g > 1 and num_channels % g != 0:
        g -= 1
    return max(1, g)


class ResidualBlockND(Module):
    """1–6 维残差卷积块（channels-last）。"""

    def __init__(self, in_channels: int, out_channels: int, ndim: int = 2,
                 kernel_size=3, stride=1, padding=None, dilation=1,
                 groups: int = 1, bias: bool = True, norm: str = "group",
                 norm_groups: Optional[int] = None, activation: str = "gelu",
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"ResidualBlockND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.in_channels = int(in_channels)
        self.out_channels = int(out_channels)
        self.kernel_size = _expand_nd(kernel_size, ndim, "kernel_size")
        self.stride = _expand_nd(stride, ndim, "stride")
        self.dilation = _expand_nd(dilation, ndim, "dilation")
        if padding is None:
            self.padding = tuple(k // 2 for k in self.kernel_size)
        else:
            self.padding = _expand_nd(padding, ndim, "padding")
        rng = rng or np.random.default_rng(0)
        self.conv1 = ConvND(self.in_channels, self.out_channels, self.kernel_size,
                            ndim, stride=self.stride, padding=self.padding,
                            dilation=self.dilation, bias=bias, groups=groups, rng=rng)
        self.norm1 = self._make_norm(self.out_channels, norm, norm_groups)
        self.act1 = self._make_act(activation)
        self.conv2 = ConvND(self.out_channels, self.out_channels, self.kernel_size,
                            ndim, stride=1, padding=self.padding,
                            dilation=self.dilation, bias=bias, groups=groups, rng=rng)
        self.norm2 = self._make_norm(self.out_channels, norm, norm_groups)
        self.shortcut = None
        if self.in_channels != self.out_channels or any(s != 1 for s in self.stride):
            self.shortcut = ConvND(self.in_channels, self.out_channels, 1, ndim,
                                   stride=self.stride, padding=0, dilation=1,
                                   bias=False, groups=1, rng=rng)
        self._modules = [self.conv1, self.norm1, self.act1, self.conv2, self.norm2]
        if self.shortcut is not None:
            self._modules.append(self.shortcut)

    @staticmethod
    def _make_norm(channels: int, norm: str, norm_groups: Optional[int]):
        if norm == "group":
            return GroupNorm(_default_group_count(channels, norm_groups), channels)
        if norm == "layer":
            return LayerNorm(channels)
        if norm in ("none", None):
            return None
        raise ValueError(f"未知 norm: {norm!r}（支持 group/layer/none）")

    @staticmethod
    def _make_act(name: str):
        if name == "gelu":
            return GELU()
        if name == "relu":
            return ReLU()
        if name in ("none", None):
            return None
        raise ValueError(f"未知 activation: {name!r}（支持 gelu/relu/none）")

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        y = self.conv1.forward(x)
        if self.norm1 is not None:
            y = self.norm1.forward(y)
        if self.act1 is not None:
            y = self.act1.forward(y)
        y = self.conv2.forward(y)
        if self.norm2 is not None:
            y = self.norm2.forward(y)
        if self.shortcut is not None:
            sc = self.shortcut.forward(x)
            if sc.shape != y.shape:
                raise ValueError(
                    f"残差分支形状 {y.shape} 与 shortcut 形状 {sc.shape} 不一致；"
                    "请调整 kernel_size/padding/stride")
        else:
            if x.shape != y.shape:
                raise ValueError(
                    f"残差分支形状 {y.shape} 与输入形状 {x.shape} 不一致；"
                    "请调整 kernel_size/padding/stride")
            sc = x
        return sc + y

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dy = self.norm2.backward(dout) if self.norm2 is not None else dout
        dy = self.conv2.backward(dy)
        if self.act1 is not None:
            dy = self.act1.backward(dy)
        if self.norm1 is not None:
            dy = self.norm1.backward(dy)
        dy = self.conv1.backward(dy)
        dsc = self.shortcut.backward(dout) if self.shortcut is not None else dout
        return dy + dsc


class ConvNeXtBlockND(Module):
    """1–6 维 ConvNeXt 块：深度卷积 + LayerNorm + 倒瓶颈 FFN + layer-scale。"""

    def __init__(self, channels: int, ndim: int = 2, kernel_size=7,
                 expansion: int = 4, layer_scale_init: float = 1e-6,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        ndim = int(ndim)
        if ndim < 1 or ndim > 6:
            raise ValueError(f"ConvNeXtBlockND 仅支持 1-6 维（当前 ndim={ndim}）")
        self.ndim = ndim
        self.channels = int(channels)
        self.kernel_size = _expand_nd(kernel_size, ndim, "kernel_size")
        if any(k <= 0 for k in self.kernel_size):
            raise ValueError("kernel_size 必须为正整数")
        if int(expansion) < 1:
            raise ValueError("expansion 必须为正整数")
        padding = tuple(k // 2 for k in self.kernel_size)
        hidden = self.channels * int(expansion)
        rng = rng or np.random.default_rng(0)
        self.dwconv = ConvND(self.channels, self.channels, self.kernel_size, ndim,
                             stride=1, padding=padding, bias=True,
                             groups=self.channels, rng=rng)
        self.norm = LayerNorm(self.channels)
        self.pw1 = ConvND(self.channels, hidden, 1, ndim, stride=1, padding=0,
                          bias=True, rng=rng)
        self.act = GELU()
        self.pw2 = ConvND(hidden, self.channels, 1, ndim, stride=1, padding=0,
                          bias=True, rng=rng)
        self.layer_scale = Param(
            np.full(self.channels, float(layer_scale_init), dtype=np.float64),
            "layer_scale")
        self._modules = [self.dwconv, self.norm, self.pw1, self.act, self.pw2]
        self._branch = None

    def local_parameters(self):
        return [("layer_scale", self.layer_scale)]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != self.ndim + 2 or x.shape[-1] != self.channels:
            raise ValueError(
                f"x 形状需为 (N, {self.ndim} 个空间维, {self.channels})，收到 {x.shape}")
        y = self.dwconv.forward(x)
        y = self.norm.forward(y)
        y = self.pw1.forward(y)
        y = self.act.forward(y)
        y = self.pw2.forward(y)
        self._branch = y
        return x + y * self.layer_scale.data

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dout = np.asarray(dout, dtype=np.float64)
        axes = tuple(range(dout.ndim - 1))
        self.layer_scale.grad += np.sum(dout * self._branch, axis=axes)
        dy = dout * self.layer_scale.data
        dy = self.pw2.backward(dy)
        dy = self.act.backward(dy)
        dy = self.pw1.backward(dy)
        dy = self.norm.backward(dy)
        dy = self.dwconv.backward(dy)
        return dout + dy