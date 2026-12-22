"""Amika 自研 RoIAlign2D / DeformableRoIAlign2D（纯 NumPy，显式反向）。

输入特征图 ``x`` 形状为 ``(N, H, W, C)``（channels-last），候选框支持两种格式：

* ``(K, 4)``：``[x1, y1, x2, y2]``，默认全部属于 batch 0；
* ``(K, 5)``：``[batch_idx, x1, y1, x2, y2]``，支持跨 batch 采样。

``offsets`` 可选，形状 ``(K, out_h, out_w, sr, sr, 2)``，其中 ``sr`` 为
``sampling_ratio``；每个采样点额外叠加 ``(dy, dx)`` 偏移，用于
Deformable RoIAlign。反向同时给出特征图梯度 ``dx``、候选框梯度
``box_grad`` 与偏移梯度 ``offset_grad``。
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np


def _pair(value, name: str) -> Tuple[int, int]:
    if isinstance(value, (int, np.integer)):
        out = (int(value), int(value))
    else:
        out = tuple(int(v) for v in value)
        if len(out) != 2:
            raise ValueError(f"{name} 必须为整数或二元组")
    return out


class RoIAlign2D:
    """二维 RoIAlign，使用双线性采样；支持候选框与特征图的显式梯度。"""

    def __init__(self, output_size=(7, 7), spatial_scale: float = 1.0,
                 sampling_ratio: int = 2, aligned: bool = False) -> None:
        self.output_size = _pair(output_size, "output_size")
        if any(v <= 0 for v in self.output_size):
            raise ValueError("output_size 必须为正整数")
        if float(spatial_scale) <= 0:
            raise ValueError("spatial_scale 必须为正数")
        if int(sampling_ratio) < 1:
            raise ValueError("sampling_ratio 必须 >= 1")
        self.spatial_scale = float(spatial_scale)
        self.sampling_ratio = int(sampling_ratio)
        self.aligned = bool(aligned)
        self.box_grad = np.zeros((0, 4), dtype=np.float64)
        self.offset_grad = np.zeros(0, dtype=np.float64)
        self._cache = None

    @staticmethod
    def _normalize_boxes(boxes: np.ndarray, n: int):
        boxes = np.asarray(boxes, dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] not in (4, 5):
            raise ValueError(f"boxes 形状需为 (K,4) 或 (K,5)，收到 {boxes.shape}")
        if boxes.shape[1] == 5:
            bidx = boxes[:, 0].astype(np.int64)
            coords = boxes[:, 1:5]
            if np.any(bidx < 0) or np.any(bidx >= n):
                raise ValueError("boxes 中的 batch 索引越界")
        else:
            bidx = np.zeros(boxes.shape[0], dtype=np.int64)
            coords = boxes
        return bidx, coords

    @staticmethod
    def _sample_corner(x: np.ndarray, b: int, yy: int, xx: int):
        if 0 <= yy < x.shape[1] and 0 <= xx < x.shape[2]:
            return x[b, yy, xx, :], True
        return np.zeros(x.shape[3], dtype=np.float64), False

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != 4:
            raise ValueError(f"x 形状需为 (N,H,W,C)，收到 {x.shape}")
        n, h, w, c = x.shape
        bidx, coords = self._normalize_boxes(boxes, n)
        k = coords.shape[0]
        oh, ow = self.output_size
        sr = self.sampling_ratio
        if offsets is None:
            offsets_arr = None
        else:
            offsets_arr = np.asarray(offsets, dtype=np.float64)
            expected = (k, oh, ow, sr, sr, 2)
            if offsets_arr.shape != expected:
                raise ValueError(f"offsets 形状需为 {expected}，收到 {offsets_arr.shape}")
        out = np.zeros((k, oh, ow, c), dtype=np.float64)
        samples = []
        s = self.spatial_scale
        shift = 0.5 if self.aligned else 0.0
        for r in range(k):
            b = int(bidx[r])
            bx1, by1, bx2, by2 = coords[r]
            x1 = bx1 * s - shift
            y1 = by1 * s - shift
            x2 = bx2 * s - shift
            y2 = by2 * s - shift
            roi_w, roi_h = x2 - x1, y2 - y1
            bin_w, bin_h = roi_w / ow, roi_h / oh
            for iy in range(oh):
                for ix in range(ow):
                    acc = np.zeros(c, dtype=np.float64)
                    for jy in range(sr):
                        for jx in range(sr):
                            y_frac = (iy + (jy + 0.5) / sr) / oh
                            x_frac = (ix + (jx + 0.5) / sr) / ow
                            py = (1.0 - y_frac) * y1 + y_frac * y2
                            px = (1.0 - x_frac) * x1 + x_frac * x2
                            if offsets_arr is not None:
                                oy = offsets_arr[r, iy, ix, jy, jx, 0]
                                ox = offsets_arr[r, iy, ix, jy, jx, 1]
                            else:
                                oy = ox = 0.0
                            sy, sx = py + oy, px + ox
                            y0 = int(np.floor(sy))
                            x0 = int(np.floor(sx))
                            wy = sy - y0
                            wx = sx - x0
                            v00, m00 = self._sample_corner(x, b, y0, x0)
                            v01, m01 = self._sample_corner(x, b, y0, x0 + 1)
                            v10, m10 = self._sample_corner(x, b, y0 + 1, x0)
                            v11, m11 = self._sample_corner(x, b, y0 + 1, x0 + 1)
                            val = ((1.0 - wy) * (1.0 - wx) * v00
                                   + (1.0 - wy) * wx * v01
                                   + wy * (1.0 - wx) * v10
                                   + wy * wx * v11)
                            acc += val
                            samples.append(dict(
                                r=r, b=b, iy=iy, ix=ix, jy=jy, jx=jx,
                                y_frac=y_frac, x_frac=x_frac,
                                wy=wy, wx=wx, v00=v00, v01=v01, v10=v10, v11=v11,
                                corners=((y0, x0, (1.0 - wy) * (1.0 - wx), m00),
                                         (y0, x0 + 1, (1.0 - wy) * wx, m01),
                                         (y0 + 1, x0, wy * (1.0 - wx), m10),
                                         (y0 + 1, x0 + 1, wy * wx, m11)),
                            ))
                    out[r, iy, ix, :] = acc / float(sr * sr)
        self._cache = (x.shape, coords, samples)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        x_shape, coords, samples = self._cache
        k = coords.shape[0]
        oh, ow = self.output_size
        sr = self.sampling_ratio
        if dout.shape != (k, oh, ow, x_shape[3]):
            raise ValueError(
                f"dout 形状需为 {(k, oh, ow, x_shape[3])}，收到 {dout.shape}")
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        box_grad = np.zeros((k, 4), dtype=np.float64)
        offset_grad = np.zeros((k, oh, ow, sr, sr, 2), dtype=np.float64)
        n_per_bin = float(sr * sr)
        scale = self.spatial_scale
        for sm in samples:
            r, b = sm["r"], sm["b"]
            g = dout[r, sm["iy"], sm["ix"], :] / n_per_bin
            for yy, xx, weight, valid in sm["corners"]:
                if valid:
                    dx[b, yy, xx, :] += g * weight
            wy, wx = sm["wy"], sm["wx"]
            v00, v01, v10, v11 = sm["v00"], sm["v01"], sm["v10"], sm["v11"]
            dval_dy = ((1.0 - wx) * (v10 - v00) + wx * (v11 - v01))
            dval_dx = ((1.0 - wy) * (v01 - v00) + wy * (v11 - v10))
            gy = float(np.sum(g * dval_dy))
            gx = float(np.sum(g * dval_dx))
            offset_grad[r, sm["iy"], sm["ix"], sm["jy"], sm["jx"], 0] += gy
            offset_grad[r, sm["iy"], sm["ix"], sm["jy"], sm["jx"], 1] += gx
            yf, xf = sm["y_frac"], sm["x_frac"]
            box_grad[r, 0] += gx * (1.0 - xf) * scale
            box_grad[r, 2] += gx * xf * scale
            box_grad[r, 1] += gy * (1.0 - yf) * scale
            box_grad[r, 3] += gy * yf * scale
        self.box_grad = box_grad
        self.offset_grad = offset_grad
        return dx

    def backward_with_box_grad(self, dout: np.ndarray):
        """返回 ``(dx, box_grad)``；使用 ``offsets`` 时可另读 ``offset_grad``。"""
        dx = self.backward(dout)
        return dx, self.box_grad.copy()


class DeformableRoIAlign2D(RoIAlign2D):
    """带采样偏移的 RoIAlign2D；``offsets`` 形状为 ``(K, oh, ow, sr, sr, 2)``。"""

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        return super().forward(x, boxes, offsets=offsets)