"""Amika 自研 RoIAlign3D / DeformableRoIAlign3D（纯 NumPy，显式反向）。

输入特征图 ``x`` 形状为 ``(N, D, H, W, C)``（channels-last，体积轴顺序为
深度/高度/宽度），候选框支持：

* ``(K, 6)``：``[x1, y1, z1, x2, y2, z2]``，默认全部属于 batch 0；
* ``(K, 7)``：``[batch_idx, x1, y1, z1, x2, y2, z2]``。

``output_size`` 顺序为 ``(out_d, out_h, out_w)``。输出网格每个 bin 内进行
``sampling_ratio^3`` 次三线性采样并取平均；可选的 ``offsets`` 形状为
``(K, out_d, out_h, out_w, sr, sr, sr, 3)``，最后 3 个分量为空间轴顺序的
``(dz, dy, dx)``。反向同时计算特征图梯度、候选框 6 坐标梯度与偏移梯度。
"""
from __future__ import annotations

import itertools
from typing import Optional, Tuple

import numpy as np


def _triple(value, name: str) -> Tuple[int, int, int]:
    if isinstance(value, (int, np.integer)):
        out = (int(value),) * 3
    else:
        out = tuple(int(v) for v in value)
        if len(out) != 3:
            raise ValueError(f"{name} 必须为整数或三元组")
    return out


class RoIAlign3D:
    """三维 RoIAlign，三线性采样 + 显式反向。"""

    def __init__(self, output_size=(1, 1, 1), spatial_scale: float = 1.0,
                 sampling_ratio: int = 2, aligned: bool = False) -> None:
        self.output_size = _triple(output_size, "output_size")
        if any(v <= 0 for v in self.output_size):
            raise ValueError("output_size 必须为正整数")
        if float(spatial_scale) <= 0:
            raise ValueError("spatial_scale 必须为正数")
        if int(sampling_ratio) < 1:
            raise ValueError("sampling_ratio 必须 >= 1")
        self.spatial_scale = float(spatial_scale)
        self.sampling_ratio = int(sampling_ratio)
        self.aligned = bool(aligned)
        self.box_grad = np.zeros((0, 6), dtype=np.float64)
        self.offset_grad = np.zeros(0, dtype=np.float64)
        self._cache = None

    @staticmethod
    def _normalize_boxes(boxes: np.ndarray, n: int):
        boxes = np.asarray(boxes, dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] not in (6, 7):
            raise ValueError(f"boxes 形状需为 (K,6) 或 (K,7)，收到 {boxes.shape}")
        if boxes.shape[1] == 7:
            bidx = boxes[:, 0].astype(np.int64)
            coords = boxes[:, 1:7]
            if np.any(bidx < 0) or np.any(bidx >= n):
                raise ValueError("boxes 中的 batch 索引越界")
        else:
            bidx = np.zeros(boxes.shape[0], dtype=np.int64)
            coords = boxes
        # coords 顺序 [x1,y1,z1,x2,y2,z2]，转为空间轴顺序 (z,y,x) 边界
        lo = coords[:, [2, 1, 0]]
        hi = coords[:, [5, 4, 3]]
        return bidx, lo, hi

    @staticmethod
    def _sample_corner(x: np.ndarray, b: int, zz: int, yy: int, xx: int):
        if 0 <= zz < x.shape[1] and 0 <= yy < x.shape[2] and 0 <= xx < x.shape[3]:
            return x[b, zz, yy, xx, :], True
        return np.zeros(x.shape[4], dtype=np.float64), False

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if x.ndim != 5:
            raise ValueError(f"x 形状需为 (N,D,H,W,C)，收到 {x.shape}")
        n = x.shape[0]
        c = x.shape[4]
        bidx, lo, hi = self._normalize_boxes(boxes, n)
        k = lo.shape[0]
        od, oh, ow = self.output_size
        sr = self.sampling_ratio
        if offsets is None:
            offsets_arr = None
        else:
            offsets_arr = np.asarray(offsets, dtype=np.float64)
            expected = (k, od, oh, ow, sr, sr, sr, 3)
            if offsets_arr.shape != expected:
                raise ValueError(f"offsets 形状需为 {expected}，收到 {offsets_arr.shape}")
        out = np.zeros((k, od, oh, ow, c), dtype=np.float64)
        samples = []
        s = self.spatial_scale
        shift = 0.5 if self.aligned else 0.0
        for r in range(k):
            b = int(bidx[r])
            lz, ly, lx = lo[r]
            hz, hy, hx = hi[r]
            z1, y1, x1 = lz * s - shift, ly * s - shift, lx * s - shift
            z2, y2, x2 = hz * s - shift, hy * s - shift, hx * s - shift
            for iz in range(od):
                for iy in range(oh):
                    for ix in range(ow):
                        acc = np.zeros(c, dtype=np.float64)
                        for jz in range(sr):
                            for jy in range(sr):
                                for jx in range(sr):
                                    zf = (iz + (jz + 0.5) / sr) / od
                                    yf = (iy + (jy + 0.5) / sr) / oh
                                    xf = (ix + (jx + 0.5) / sr) / ow
                                    pz = (1.0 - zf) * z1 + zf * z2
                                    py = (1.0 - yf) * y1 + yf * y2
                                    px = (1.0 - xf) * x1 + xf * x2
                                    if offsets_arr is not None:
                                        dz = offsets_arr[r, iz, iy, ix, jz, jy, jx, 0]
                                        dy = offsets_arr[r, iz, iy, ix, jz, jy, jx, 1]
                                        dx = offsets_arr[r, iz, iy, ix, jz, jy, jx, 2]
                                    else:
                                        dz = dy = dx = 0.0
                                    sz, sy, sx = pz + dz, py + dy, px + dx
                                    z0, y0, x0 = (int(np.floor(sz)), int(np.floor(sy)),
                                                  int(np.floor(sx)))
                                    fz, fy, fx = sz - z0, sy - y0, sx - x0
                                    fracs = (fz, fy, fx)
                                    corners = []
                                    val = np.zeros(c, dtype=np.float64)
                                    for bits in itertools.product((0, 1), repeat=3):
                                        zc, yc, xc = z0 + bits[0], y0 + bits[1], x0 + bits[2]
                                        vals, valid = self._sample_corner(x, b, zc, yc, xc)
                                        weight = 1.0
                                        for a, bit in enumerate(bits):
                                            weight *= fracs[a] if bit else (1.0 - fracs[a])
                                        val += weight * vals
                                        corners.append(dict(zc=zc, yc=yc, xc=xc,
                                                            weight=weight, valid=valid,
                                                            bits=bits, vals=vals))
                                    acc += val
                                    samples.append(dict(
                                        r=r, b=b, iz=iz, iy=iy, ix=ix,
                                        jz=jz, jy=jy, jx=jx, zf=zf, yf=yf, xf=xf,
                                        fracs=fracs, corners=corners))
                        out[r, iz, iy, ix, :] = acc / float(sr ** 3)
        self._cache = (x.shape, lo, hi, samples)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        x_shape, lo, hi, samples = self._cache
        k = lo.shape[0]
        od, oh, ow = self.output_size
        sr = self.sampling_ratio
        c = x_shape[4]
        if dout.shape != (k, od, oh, ow, c):
            raise ValueError(
                f"dout 形状需为 {(k, od, oh, ow, c)}，收到 {dout.shape}")
        dout = np.asarray(dout, dtype=np.float64)
        dx = np.zeros(x_shape, dtype=np.float64)
        box_grad = np.zeros((k, 6), dtype=np.float64)
        offset_grad = np.zeros((k, od, oh, ow, sr, sr, sr, 3), dtype=np.float64)
        n_per_bin = float(sr ** 3)
        scale = self.spatial_scale
        for sm in samples:
            r, b = sm["r"], sm["b"]
            g = dout[r, sm["iz"], sm["iy"], sm["ix"], :] / n_per_bin
            for cn in sm["corners"]:
                if cn["valid"]:
                    dx[b, cn["zc"], cn["yc"], cn["xc"], :] += g * cn["weight"]
            fracs = sm["fracs"]
            dval = np.zeros((3, c), dtype=np.float64)
            for cn in sm["corners"]:
                for a in range(3):
                    dw = 1.0
                    for ax, bit in enumerate(cn["bits"]):
                        if ax == a:
                            continue
                        dw *= fracs[ax] if bit else (1.0 - fracs[ax])
                    if cn["bits"][a] == 0:
                        dw = -dw
                    dval[a] += dw * cn["vals"]
            gz = float(np.sum(g * dval[0]))
            gy = float(np.sum(g * dval[1]))
            gx = float(np.sum(g * dval[2]))
            offset_grad[r, sm["iz"], sm["iy"], sm["ix"],
                        sm["jz"], sm["jy"], sm["jx"], 0] += gz
            offset_grad[r, sm["iz"], sm["iy"], sm["ix"],
                        sm["jz"], sm["jy"], sm["jx"], 1] += gy
            offset_grad[r, sm["iz"], sm["iy"], sm["ix"],
                        sm["jz"], sm["jy"], sm["jx"], 2] += gx
            zf, yf, xf = sm["zf"], sm["yf"], sm["xf"]
            # box 顺序 [x1, y1, z1, x2, y2, z2]
            box_grad[r, 0] += gx * (1.0 - xf) * scale
            box_grad[r, 3] += gx * xf * scale
            box_grad[r, 1] += gy * (1.0 - yf) * scale
            box_grad[r, 4] += gy * yf * scale
            box_grad[r, 2] += gz * (1.0 - zf) * scale
            box_grad[r, 5] += gz * zf * scale
        self.box_grad = box_grad
        self.offset_grad = offset_grad
        return dx

    def backward_with_box_grad(self, dout: np.ndarray):
        dx = self.backward(dout)
        return dx, self.box_grad.copy()


class DeformableRoIAlign3D(RoIAlign3D):
    """带三线性采样偏移的 RoIAlign3D。"""

    def forward(self, x: np.ndarray, boxes: np.ndarray,
                offsets: Optional[np.ndarray] = None) -> np.ndarray:
        return super().forward(x, boxes, offsets=offsets)