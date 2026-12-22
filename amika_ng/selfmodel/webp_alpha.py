"""自研纯 NumPy/标准库 WebP 独立 alpha（ALPH chunk）解码与 VP8 头解析。

实现 RFC 9649 第 2.7.1.2 节：
- ALPH 首字节：压缩方式 C（0 原始字节 / 1 VP8L image-stream）、过滤 F（0..3）、预处理 P；
- 压缩 alpha 的 VP8L image-stream 复用自研 ``decode_vp8l_image_stream``，取绿色通道；
- 原始 alpha 直接读取 width*height 字节；
- 支持无过滤 / 水平 / 垂直 / 梯度四种 alpha 预测滤波。

边界：本模块解码独立 alpha 通道本身；有损 VP8 颜色像素解码仍不在纯 NumPy 主核心内，
由 ``media.decode_webp_bytes`` 在需要时回退到可选 Pillow，并明确报告能力。
"""
from __future__ import annotations

from typing import List

import numpy as np

from .webp_lossless import decode_vp8l_image_stream

_ALPH_COMP_METHODS = {0: "raw", 1: "vp8l"}
_ALPH_FILTERS = {0: "none", 1: "horizontal", 2: "vertical", 3: "gradient"}


def parse_alph_header(header_byte: int) -> dict:
    """解析 ALPH chunk 首字节的 C/F/P/保留位。"""
    return {
        "compression_method": header_byte & 0x3,
        "compression": _ALPH_COMP_METHODS.get(header_byte & 0x3, "reserved"),
        "filter_method": (header_byte >> 2) & 0x3,
        "filter": _ALPH_FILTERS.get((header_byte >> 2) & 0x3, "reserved"),
        "preprocessing": (header_byte >> 4) & 0x3,
        "reserved": (header_byte >> 6) & 0x3,
    }


def _apply_alpha_filter(values: np.ndarray, width: int, height: int, filt: int) -> np.ndarray:
    if filt == 0:
        return values.astype(np.uint8, copy=False)
    out = np.empty((height, width), dtype=np.uint8)
    if filt == 1:  # 水平滤波：左像素预测；最左列用上一行同列
        out[0] = (np.cumsum(values[0].astype(np.int64)) & 0xFF).astype(np.uint8)
        for y in range(1, height):
            out[y] = ((np.cumsum(values[y].astype(np.int64))
                       + int(out[y - 1, 0])) & 0xFF).astype(np.uint8)
        return out
    if filt == 2:  # 垂直滤波：上像素预测；最顶行用左侧像素
        out[0] = (np.cumsum(values[0].astype(np.int64)) & 0xFF).astype(np.uint8)
        for y in range(1, height):
            out[y] = ((out[y - 1].astype(np.int64) + values[y]) & 0xFF).astype(np.uint8)
        return out
    if filt == 3:  # 梯度滤波：clip(A + B - C)；边界按规范退化
        for y in range(height):
            for x in range(width):
                if y == 0 and x == 0:
                    pred = 0
                elif y == 0:
                    pred = int(out[0, x - 1])
                elif x == 0:
                    pred = int(out[y - 1, 0])
                else:
                    a = int(out[y, x - 1])
                    b = int(out[y - 1, x])
                    c = int(out[y - 1, x - 1])
                    pred = a + b - c
                    if pred < 0:
                        pred = 0
                    elif pred > 255:
                        pred = 255
                out[y, x] = (pred + int(values[y, x])) & 0xFF
        return out
    raise ValueError(f"ALPH filter_method 无效: {filt}")


def decode_webp_alpha(payload: bytes, width: int, height: int) -> np.ndarray:
    """解码 WebP ALPH chunk payload 为 uint8 (H,W) alpha 平面。"""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0 or width > 16384 or height > 16384:
        raise ValueError(f"ALPH 画布尺寸无效: {width}x{height}")
    if len(payload) < 1:
        raise ValueError("ALPH chunk 为空")
    header = parse_alph_header(payload[0])
    method = header["compression_method"]
    filt = header["filter_method"]
    if method == 0:
        need = width * height
        if len(payload) - 1 < need:
            raise ValueError(f"ALPH 原始数据长度不足: 需要 {need} 字节，实际 {len(payload) - 1}")
        values = np.frombuffer(payload[1:1 + need], dtype=np.uint8).reshape(height, width)
    elif method == 1:
        pixels: List[int] = decode_vp8l_image_stream(payload[1:], width, height)
        if len(pixels) != width * height:
            raise ValueError("ALPH VP8L 解码像素数量与画布不符")
        arr = np.empty((height, width), dtype=np.uint8)
        for i, p in enumerate(pixels):
            y, x = divmod(i, width)
            arr[y, x] = (p >> 8) & 0xFF  # alpha 存在绿色通道
        values = arr
    else:
        raise ValueError(f"ALPH compression_method={method} 为保留值，不支持解码")
    return _apply_alpha_filter(values, width, height, filt)


def inspect_vp8_bytes(payload: bytes) -> dict:
    """解析 VP8 chunk 的未压缩帧标签与关键帧头（不含熵解码像素）。"""
    if len(payload) < 10:
        raise ValueError("VP8 数据过短")
    tag = payload[0] | (payload[1] << 8) | (payload[2] << 16)
    frame_type = tag & 0x1
    info = {
        "frame_type": "keyframe" if frame_type == 0 else "interframe",
        "version": (tag >> 1) & 0x7,
        "show_frame": bool((tag >> 4) & 0x1),
        "first_part_size": (tag >> 5) & 0x7FFFF,
    }
    if frame_type != 0:
        return info
    if payload[3:6] != b"\x9d\x01\x2a":
        raise ValueError("VP8 关键帧起始码无效（期望 9d 01 2a）")
    w_field = int.from_bytes(payload[6:8], "little")
    h_field = int.from_bytes(payload[8:10], "little")
    info.update({
        "width": w_field & 0x3FFF,
        "height": h_field & 0x3FFF,
        "horizontal_scale": (w_field >> 14) & 0x3,
        "vertical_scale": (h_field >> 14) & 0x3,
    })
    return info