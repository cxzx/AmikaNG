"""块级 FP4 权重量化（clean-room 自研，思想借鉴 OCP MXFP4 / gpt-oss 公开做法，未复制源码）。

公开思想（只读研读，见 docs/cleanroom_oss_landscape_2026.md §6）：
- 每 32 个数共享一个 8-bit 指数缩放（E8M0，bias=127），数值本体是 4-bit FP4(E2M1) 表：
  ±{0, 0.5, 1, 1.5, 2, 3, 4, 6}；
- 两个 4-bit 索引打包进 1 字节；解码 value = lut[idx] * 2^(scale-127)；
- 只量化 MoE 专家权重，注意力/归一化等保持全精度。

本文件为自研 NumPy 实现（量化/打包/解包/反量化），不引用任何第三方代码。
与公开做法的差异（自研取舍）：按张量展平后连续 32 个数分块（而非按行对齐），
小张量不浪费填充；块指数取 ceil(log2(amax/6))，保证不超过 FP4 最大幅值、不做饱和截断。
"""
from __future__ import annotations

import numpy as np

BLOCK_SIZE = 32
# FP4(E2M1) 幅值表（公开标准数值格），索引 0..7 为正幅值，最高位为符号位
FP4_MAGNITUDES = np.array([0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0], dtype=np.float64)
_FP4_ALL = np.concatenate([FP4_MAGNITUDES, -FP4_MAGNITUDES])


def _best_index(ratio: np.ndarray) -> np.ndarray:
    """对每个数取最近的 FP4 索引（0..15，低 3 位幅值，第 4 位符号）。"""
    sign = (ratio < 0).astype(np.uint8)
    mag = np.abs(ratio)
    diff = np.abs(mag[..., None] - FP4_MAGNITUDES)
    idx = np.argmin(diff, axis=-1).astype(np.uint8)
    return (sign << 3) | idx


def quantize_fp4_blockwise(w: np.ndarray, block_size: int = BLOCK_SIZE):
    """块级 FP4 量化（展平后按 block_size 连续分块）。

    返回 (packed, scales, n_elements)：
      packed: uint8 一维数组，长度 = ceil(n/block_size)*block_size/2（两个索引拼一字节，低半字节在前）；
      scales: uint8 一维数组，长度 = 分块数（E8M0 指数，bias=127）；
      n_elements: 原始元素个数（反量化还原形状用）。
    """
    a = np.asarray(w)
    flat = a.reshape(-1).astype(np.float64)
    n = flat.size
    if n == 0:
        raise ValueError("weight 不能为空")
    pad = (-n) % block_size
    if pad:
        flat = np.concatenate([flat, np.zeros(pad, dtype=np.float64)])
    blocks = flat.reshape(-1, block_size)
    amax = np.max(np.abs(blocks), axis=-1)                      # (G,)
    with np.errstate(divide="ignore"):
        e = np.where(amax > 0, np.ceil(np.log2(np.maximum(amax, 1e-300) / 6.0)), 0.0)
    e = np.clip(e, -127.0, 127.0).astype(np.int32)
    scale = np.ldexp(np.ones_like(amax), e)                     # 2^e
    ratio = blocks / scale[:, None]
    idx = _best_index(ratio).reshape(-1, block_size)            # (G, block_size)
    idx2 = idx.reshape(-1, 2)
    packed = (idx2[:, 0] | (idx2[:, 1] << 4)).astype(np.uint8)
    scales = (e + 127).astype(np.uint8)
    return packed, scales, n


def dequantize_fp4_blockwise(packed: np.ndarray, scales: np.ndarray, n_elements: int,
                             block_size: int = BLOCK_SIZE, dtype=np.float64) -> np.ndarray:
    """块级 FP4 反量化（与 quantize_fp4_blockwise 配对），返回展平的一维数组。"""
    p = np.asarray(packed).reshape(-1)
    n_pad = p.size * 2
    idx = np.empty(n_pad, dtype=np.uint8)
    idx[0::2] = p & 0x0F
    idx[1::2] = p >> 4
    vals = _FP4_ALL[idx].reshape(-1, block_size)
    exps = np.asarray(scales).reshape(-1).astype(np.int32) - 127
    out = np.ldexp(vals, exps[:, None]).reshape(-1)[:int(n_elements)]
    return out.astype(dtype)


class QuantizedWeight:
    """量化权重容器：持有 packed/scales，按需反量化并统计体积。"""

    def __init__(self, packed: np.ndarray, scales: np.ndarray, n_elements: int,
                 shape=None, block_size: int = BLOCK_SIZE):
        self.packed = packed
        self.scales = scales
        self.n_elements = int(n_elements)
        self.shape = tuple(shape) if shape is not None else (self.n_elements,)
        self.block_size = block_size
        self._deq = None

    @classmethod
    def from_tensor(cls, w: np.ndarray, block_size: int = BLOCK_SIZE) -> "QuantizedWeight":
        packed, scales, n = quantize_fp4_blockwise(w, block_size)
        return cls(packed, scales, n, np.asarray(w).shape, block_size)

    def dequantize(self, dtype=np.float64) -> np.ndarray:
        if self._deq is None or self._deq.dtype != dtype:
            flat = dequantize_fp4_blockwise(self.packed, self.scales, self.n_elements,
                                            self.block_size, dtype=dtype)
            self._deq = flat.reshape(self.shape)
        return self._deq

    @property
    def nbytes(self) -> int:
        """打包后占用字节数（nibble + 每 32 数 1 字节指数）。"""
        return int(self.packed.nbytes + self.scales.nbytes)


def quantize_tensor(w: np.ndarray, block_size: int = BLOCK_SIZE):
    """便捷函数：返回 (dequantized, info)，info 含相对误差与压缩比。"""
    qw = QuantizedWeight.from_tensor(w, block_size)
    deq = qw.dequantize(dtype=np.float64)
    src = np.asarray(w, dtype=np.float64)
    denom = float(np.sqrt(np.mean(src ** 2))) or 1.0
    rel = float(np.sqrt(np.mean((src - deq) ** 2)) / denom)
    info = {
        "n_elements": qw.n_elements,
        "packed_bytes": qw.nbytes,
        "fp32_bytes": src.size * 4,
        "ratio": round((src.size * 4) / max(1, qw.nbytes), 2),
        "rel_rms_err": round(rel, 5),
        "max_abs_err": round(float(np.max(np.abs(src - deq))), 6),
    }
    return deq, info