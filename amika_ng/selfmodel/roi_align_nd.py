"""Amika 自研 N 维 RoIAlign（1–6 维，纯 NumPy，显式反向）。

面向高维特征图/体数据的通用 RoIAlign：

* 输入 ``x``：``(N, *spatial, C)``，channels-last；
* 候选框：``(K, 2*d)`` 或 ``(K, 1+2*d)``（首列为 batch 索引），坐标按
  “图像式逆序”排列，即最后一个空间轴在前：2D 为 ``[x1,y1,x2,y2]``，
  3D 为 ``[x1,y1,z1,x2,y2,z2]``，4D 为 ``[x1,y1,z1,w1,x2,y2,z2,w2]``；
* ``output_size``：按空间轴顺序的整数或 d 元组；
* 可选 ``offsets``：``(K, *out_spatial, *([sr]*d), d)``，最后一维按空间轴
  顺序排列，用于可变形 RoIAlign。

前向使用零边界多线性采样并在每个 bin 内平均，反向同时计算特征图梯度、
候选框梯度与偏移梯度。2D/3D 的常用入口仍保留在 ``RoIAlign2D`` /
``RoIAlign3D``；本模块补齐 4–6 维并同时提供通用 ``RoIAlignND``。
"""
from __future__ import annotations

import itertools
from typing import Optional, Tuple

import numpy as np


def _expand_nd(value, ndim: int, name: str) -> Tuple[int, ...]:
    if isinstance(value, (int, np.integer)):
        out = (int(value),) * ndim
    else:
        out = tuple(int(v) for v in value)
        if len(out) != ndim:
            raise ValueError(f"{name} 需要 {ndim} 维参数，收到 {value!r}")
    return out


class RoIAlignND:
    """1–6 维 RoIAlign，零边界多线性采样 + 显式反向。"""

    def __init__(self, ndim: int, output_size, spatial_scale: float = 1.0,
                 sampling_ratio: int = 2, aligned: bool = False) -> None:
        self.ndim = int(ndim)
        if self.ndim < 1 or self.ndim > 6:
            raise ValueError(f"RoIAlignND 仅支持 1-6 维（当前 ndim={self.ndim}）")
        self.output_size = _expand_nd(output_size, self.ndim, "output_size")
        if any(v <= 0 for v in self.output_size):
            raise ValueError("output_size 必须为正整数")
        if float(spatial_scale) <= 0:
            raise ValueError("spatial_scale 必须为正数")
        if int(sampling_ratio) < 1:
            raise ValueError("sampling_ratio 必须 >= 1")
        self.spatial_scale = float(spatial_scale)
        self.sampling_ratio = int(sampling_ratio)
        self.aligned = bool(aligned)
        self.box_grad = np.zeros((0, 2 * self.ndim), dtype=np.float64)
        self.offset_grad = np.zeros(0, dtype=np.float64)
        self._cache = None

    def _normalize_boxes(self, boxes: np.ndarray, n: int):
        d = self.ndim
        boxes = np.asarray(boxes, dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] not in (2 * d, 2 * d + 1):
            raise ValueError(
                f"boxes 形状需为 (K,{2 * d}) 或 (K,{2 * d + 1})，收到 {boxes.shape}")
        if boxes.shape[1] == 2 * d + 1:
            bidx = boxes[:, 0].astype(np.int64)
            coords = boxes[:, 1:]
            if np.any(bidx < 0) or np.any(bidx >= n):
                raise ValueError("boxes 中的 batch 索引越界")
        else:
            bidx = np.zeros(boxes.shape[0], dtype=np.int64)
            coords = boxes
        # 逆序映射：空间轴 a 对应 box 分量索引 d-1-a
        order = list(range(d - 1, -1, -1))
        lo = coords[:, order]
        hi = coords[:, [d + o for o in order]]
        return bidx, lo, hi

    @staticmethod
    def _corners_nd(ndim: int):
        return list(itertools.product((0, 1), repeat=ndim))

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        d = self.ndim
        if x.ndim != d + 2:
            raise ValueError(
                f"x 形状需为 (N, {d} 个空间维, C)，收到 {x.shape}")
        n = x.shape[0]
        spatial = x.shape[1:-1]
        c = x.shape[-1]
        bidx, lo, hi = self._normalize_boxes(boxes, n)
        k_rois = lo.shape[0]
        out_size = self.output_size
        sr = self.sampling_ratio
        if offsets is None:
            offsets_arr = None
        else:
            offsets_arr = np.asarray(offsets, dtype=np.float64)
            expected = ((k_rois,) + out_size + (sr,) * d + (d,))
            if offsets_arr.shape != expected:
                raise ValueError(f"offsets 形状需为 {expected}，收到 {offsets_arr.shape}")
        out = np.zeros((k_rois,) + out_size + (c,), dtype=np.float64)
        samples = []
        scale = self.spatial_scale
        shift = 0.5 if self.aligned else 0.0
        corner_bits = self._corners_nd(d)
        for r in range(k_rois):
            b = int(bidx[r])
            low = lo[r] * scale - shift
            high = hi[r] * scale - shift
            for out_idx in itertools.product(*[range(o) for o in out_size]):
                acc = np.zeros(c, dtype=np.float64)
                for sample_idx in itertools.product(range(sr), repeat=d):
                    box_fracs = tuple(
                        (out_idx[a] + (sample_idx[a] + 0.5) / sr) / out_size[a]
                        for a in range(d)
                    )
                    pos = []
                    for a in range(d):
                        p = (1.0 - box_fracs[a]) * low[a] + box_fracs[a] * high[a]
                        if offsets_arr is not None:
                            p = p + offsets_arr[(r,) + out_idx + sample_idx + (a,)]
                        pos.append(p)
                    floors = [int(np.floor(p)) for p in pos]
                    fracs = [pos[a] - floors[a] for a in range(d)]
                    corners = []
                    val = np.zeros(c, dtype=np.float64)
                    for bits in corner_bits:
                        coords = tuple(floors[a] + bits[a] for a in range(d))
                        valid = all(0 <= coords[a] < spatial[a] for a in range(d))
                        if valid:
                            vals = x[(b,) + coords + (slice(None),)]
                        else:
                            vals = np.zeros(c, dtype=np.float64)
                        weight = 1.0
                        for a, bit in enumerate(bits):
                            weight *= fracs[a] if bit else (1.0 - fracs[a])
                        val += weight * vals
                        corners.append(dict(bits=bits, coords=coords,
                                            weight=weight, valid=valid, vals=vals))
                    acc += val
                    samples.append(dict(
                        r=r, b=b, out_idx=out_idx, sample_idx=sample_idx,
                        box_fracs=box_fracs, fracs=fracs, corners=corners,
                    ))
                out[(r,) + out_idx + (slice(None),)] = acc / float(sr ** d)
        self._cache = (x.shape, lo, hi, samples)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        x_shape, lo, hi, samples = self._cache
        d = self.ndim
        k_rois = lo.shape[0]
        out_size = self.output_size
        sr = self.sampling_ratio
        c = x_shape[-1]
        if dout.shape != (k_rois,) + out_size + (c,):
            raise ValueError(
                f"dout 形状需为 {(k_rois,) + out_size + (c,)}，收到 {dout.shape}")
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        box_grad = np.zeros((k_rois, 2 * d), dtype=np.float64)
        offset_grad = np.zeros((k_rois,) + out_size + (sr,) * d + (d,),
                               dtype=np.float64)
        n_per_bin = float(sr ** d)
        scale = self.spatial_scale
        for sm in samples:
            r, b = sm["r"], sm["b"]
            g = dout[(r,) + sm["out_idx"] + (slice(None),)] / n_per_bin
            for cn in sm["corners"]:
                if cn["valid"]:
                    dx[(b,) + cn["coords"] + (slice(None),)] += g * cn["weight"]
            fracs = sm["fracs"]
            dvals = [np.zeros(c, dtype=np.float64) for _ in range(d)]
            for cn in sm["corners"]:
                for a in range(d):
                    dw = 1.0
                    for ax, bit in enumerate(cn["bits"]):
                        if ax == a:
                            continue
                        dw *= fracs[ax] if bit else (1.0 - fracs[ax])
                    if cn["bits"][a] == 0:
                        dw = -dw
                    dvals[a] += dw * cn["vals"]
            for a in range(d):
                g_axis = float(np.sum(g * dvals[a]))
                offset_grad[(r,) + sm["out_idx"] + sm["sample_idx"] + (a,)] += g_axis
                coord_idx = d - 1 - a
                frac = sm["box_fracs"][a]
                box_grad[r, coord_idx] += g_axis * (1.0 - frac) * scale
                box_grad[r, d + coord_idx] += g_axis * frac * scale
        self.box_grad = box_grad
        self.offset_grad = offset_grad
        return dx

    def backward_with_box_grad(self, dout: np.ndarray):
        dx = self.backward(dout)
        return dx, self.box_grad.copy()


class DeformableRoIAlignND(RoIAlignND):
    """强制使用采样偏移的通用可变形 RoIAlignND。"""

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        if offsets is None:
            raise ValueError("DeformableRoIAlignND 需要显式 offsets")
        return super().forward(x, boxes, offsets=offsets)


def _make_wrapper(ndim: int, deformable: bool = False):
    base = DeformableRoIAlignND if deformable else RoIAlignND

    class _RoIAlignFixedDim(base):
        def __init__(self, output_size, spatial_scale: float = 1.0,
                     sampling_ratio: int = 2, aligned: bool = False) -> None:
            super().__init__(ndim, output_size, spatial_scale=spatial_scale,
                             sampling_ratio=sampling_ratio, aligned=aligned)

    _RoIAlignFixedDim.__name__ = (
        f"DeformableRoIAlign{ndim}D" if deformable else f"RoIAlign{ndim}D")
    _RoIAlignFixedDim.__qualname__ = _RoIAlignFixedDim.__name__
    return _RoIAlignFixedDim


RoIAlign4D = _make_wrapper(4)
RoIAlign5D = _make_wrapper(5)
RoIAlign6D = _make_wrapper(6)
DeformableRoIAlign4D = _make_wrapper(4, deformable=True)
DeformableRoIAlign5D = _make_wrapper(5, deformable=True)
DeformableRoIAlign6D = _make_wrapper(6, deformable=True)