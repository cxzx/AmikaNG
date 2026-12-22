"""自研纯 NumPy/标准库 WebP Lossless（VP8L）解码器。

实现 RFC 9649 第 3 节的 VP8L 无损/带 alpha 像素解码：
- LSB-first 比特流读取、canonical Huffman（simple/normal prefix code）
- 元前缀码（meta prefix codes）、LZ77 前缀编码与二维距离映射、颜色缓存
- 四种可逆变换：Predictor、Color、SubtractGreen、ColorIndexing（含像素打包）
- 静态 VP8L 与 VP8X/VP8L 容器；全 VP8L 帧的 ANMF 动画画布合成

边界：仅实现无损 VP8L；有损 ``VP8 `` 比特流与 ALPH 辅助块不在本模块范围内，
由 ``media.decode_webp_bytes`` 按需回退到可选 Pillow 后端并明确报告能力。
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np


# --------------------------------------------------------------------------- #
# 比特流与 Huffman
# --------------------------------------------------------------------------- #
class _BitReader:
    """VP8L 的 LSB-first 位读取器（带 64 位缓冲，越界立即报错）。"""

    __slots__ = ("data", "pos", "buf", "nbits")

    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = int(pos)
        self.buf = 0
        self.nbits = 0

    def read_bits(self, n: int) -> int:
        if n == 0:
            return 0
        while self.nbits < n:
            if self.pos >= len(self.data):
                raise ValueError("VP8L 比特流意外结束")
            self.buf |= int(self.data[self.pos]) << self.nbits
            self.pos += 1
            self.nbits += 8
        val = self.buf & ((1 << n) - 1)
        self.buf >>= n
        self.nbits -= n
        return val


class _Huffman:
    """canonical Huffman 解码器。

    VP8L 的 Huffman 码在比特流中按 canonical 码的 MSB-first 顺序出现
    （libwebp 用 bit-reversed key 建表）；这里逐位读出并比较 ``(长度, 码字)``。
    单叶节点不消耗比特，直接返回唯一符号。
    """

    __slots__ = ("single", "by_len", "max_len")

    def __init__(self, single: Optional[int], by_len: dict, max_len: int):
        self.single = single
        self.by_len = by_len
        self.max_len = max_len

    def read(self, reader: _BitReader) -> int:
        if self.single is not None:
            return self.single
        code = 0
        for length in range(1, self.max_len + 1):
            code = (code << 1) | reader.read_bits(1)
            sym = self.by_len.get((length, code))
            if sym is not None:
                return sym
        raise ValueError("VP8L Huffman 码无效")


def _build_huffman(lengths: List[int]) -> _Huffman:
    nonzero = [(sym, ln) for sym, ln in enumerate(lengths) if ln]
    if not nonzero:
        raise ValueError("VP8L Huffman 码表为空")
    if any(ln < 0 or ln > 15 for _, ln in nonzero):
        raise ValueError("VP8L Huffman 码长超出 1..15")
    if len(nonzero) == 1:
        # 单叶树：规范要求即使标记长度为 1 也不消耗比特
        return _Huffman(nonzero[0][0], {}, 0)
    max_len = max(ln for _, ln in nonzero)
    bl_count = [0] * (max_len + 1)
    for _, ln in nonzero:
        bl_count[ln] += 1
    if sum(1 << (15 - ln) for _, ln in nonzero) != (1 << 15):
        raise ValueError("VP8L Huffman 码树不完整")
    next_code = [0] * (max_len + 1)
    code = 0
    for bits in range(1, max_len + 1):
        code = (code + bl_count[bits - 1]) << 1
        next_code[bits] = code
    by_len = {}
    for sym, ln in sorted(nonzero, key=lambda x: (x[1], x[0])):
        c = next_code[ln]
        next_code[ln] += 1
        by_len[(ln, c)] = sym
    return _Huffman(None, by_len, max_len)


_CODE_LENGTH_ORDER = [17, 18, 0, 1, 2, 3, 4, 5, 16, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]


def _read_huffman(reader: _BitReader, alphabet_size: int) -> _Huffman:
    if alphabet_size <= 0:
        raise ValueError("VP8L Huffman 字母表大小无效")
    simple = reader.read_bits(1)
    if simple:
        num_symbols = reader.read_bits(1) + 1
        first_8 = reader.read_bits(1)
        s0 = reader.read_bits(1 + 7 * first_8)
        if s0 >= alphabet_size:
            raise ValueError("VP8L simple Huffman 符号越界")
        lengths = [0] * alphabet_size
        lengths[s0] = 1
        if num_symbols == 2:
            s1 = reader.read_bits(8)
            if s1 >= alphabet_size:
                raise ValueError("VP8L simple Huffman 第二符号越界")
            lengths[s1] = 1
        return _build_huffman(lengths)

    num_code_lengths = 4 + reader.read_bits(4)
    cl_lengths = [0] * 19
    for i in range(num_code_lengths):
        cl_lengths[_CODE_LENGTH_ORDER[i]] = reader.read_bits(3)
    cl_huff = _build_huffman(cl_lengths)

    if reader.read_bits(1):
        length_nbits = 2 + 2 * reader.read_bits(3)
        max_symbol = 2 + reader.read_bits(length_nbits)
    else:
        max_symbol = alphabet_size
    if max_symbol > alphabet_size:
        raise ValueError(f"VP8L max_symbol={max_symbol} 超出字母表 {alphabet_size}")

    lengths = [0] * alphabet_size
    symbol = 0
    code_space = 1 << 15
    prev_nonzero = 8
    remaining = max_symbol
    # 注意：max_symbol 限制的是“码长编码符号”的读取次数，不是展开后的长度个数；
    # 即使码空间已经填满，剩余到 max_symbol 的零长度游程仍必须从流中读完。
    while symbol < alphabet_size and remaining > 0:
        remaining -= 1
        code = cl_huff.read(reader)
        if code < 16:
            lengths[symbol] = code
            symbol += 1
            if code > 0:
                code_space -= 1 << (15 - code)
                prev_nonzero = code
                if code_space < 0:
                    raise ValueError("VP8L Huffman 码长溢占码空间")
        elif code == 16:
            repeat = reader.read_bits(2) + 3
            if symbol + repeat > alphabet_size:
                raise ValueError("VP8L Huffman code 16 超出字母表")
            for _ in range(repeat):
                lengths[symbol] = prev_nonzero
                symbol += 1
            code_space -= (1 << (15 - prev_nonzero)) * repeat
            if code_space < 0:
                raise ValueError("VP8L Huffman 码长溢占码空间")
        elif code == 17:
            repeat = reader.read_bits(3) + 3
            if symbol + repeat > alphabet_size:
                raise ValueError("VP8L Huffman code 17 超出字母表")
            symbol += repeat
        elif code == 18:
            repeat = reader.read_bits(7) + 11
            if symbol + repeat > alphabet_size:
                raise ValueError("VP8L Huffman code 18 超出字母表")
            symbol += repeat
        else:  # pragma: no cover - cl_huff 最多解出 0..18
            raise ValueError("VP8L Huffman code-length 符号无效")
    return _build_huffman(lengths)


# --------------------------------------------------------------------------- #
# 距离映射与 LZ77 前缀码
# --------------------------------------------------------------------------- #
_DISTANCE_MAP = [
    (0, 1), (1, 0), (1, 1), (-1, 1), (0, 2), (2, 0), (1, 2),
    (-1, 2), (2, 1), (-2, 1), (2, 2), (-2, 2), (0, 3), (3, 0),
    (1, 3), (-1, 3), (3, 1), (-3, 1), (2, 3), (-2, 3), (3, 2),
    (-3, 2), (0, 4), (4, 0), (1, 4), (-1, 4), (4, 1), (-4, 1),
    (3, 3), (-3, 3), (2, 4), (-2, 4), (4, 2), (-4, 2), (0, 5),
    (3, 4), (-3, 4), (4, 3), (-4, 3), (5, 0), (1, 5), (-1, 5),
    (5, 1), (-5, 1), (2, 5), (-2, 5), (5, 2), (-5, 2), (4, 4),
    (-4, 4), (3, 5), (-3, 5), (5, 3), (-5, 3), (0, 6), (6, 0),
    (1, 6), (-1, 6), (6, 1), (-6, 1), (2, 6), (-2, 6), (6, 2),
    (-6, 2), (4, 5), (-4, 5), (5, 4), (-5, 4), (3, 6), (-3, 6),
    (6, 3), (-6, 3), (0, 7), (7, 0), (1, 7), (-1, 7), (5, 5),
    (-5, 5), (7, 1), (-7, 1), (4, 6), (-4, 6), (6, 4), (-6, 4),
    (2, 7), (-2, 7), (7, 2), (-7, 2), (3, 7), (-3, 7), (7, 3),
    (-7, 3), (5, 6), (-5, 6), (6, 5), (-6, 5), (8, 0), (4, 7),
    (-4, 7), (7, 4), (-7, 4), (8, 1), (8, 2), (6, 6), (-6, 6),
    (8, 3), (5, 7), (-5, 7), (7, 5), (-7, 5), (8, 4), (6, 7),
    (-6, 7), (7, 6), (-7, 6), (8, 5), (7, 7), (-7, 7), (8, 6),
    (8, 7),
]


def _read_prefix_value(reader: _BitReader, prefix_code: int) -> int:
    if prefix_code < 0 or prefix_code >= 40:
        raise ValueError(f"VP8L 前缀码越界: {prefix_code}")
    if prefix_code < 4:
        return prefix_code + 1
    extra_bits = (prefix_code - 2) >> 1
    offset = (2 + (prefix_code & 1)) << extra_bits
    return offset + reader.read_bits(extra_bits) + 1


# --------------------------------------------------------------------------- #
# 图像数据解码（color cache + meta prefix + prefix groups + LZ77）
# --------------------------------------------------------------------------- #
class _PrefixGroup:
    __slots__ = ("green", "red", "blue", "alpha", "dist")

    def __init__(self, green, red, blue, alpha, dist):
        self.green = green
        self.red = red
        self.blue = blue
        self.alpha = alpha
        self.dist = dist


def _read_prefix_group(reader: _BitReader, cache_bits: int) -> _PrefixGroup:
    cache_size = (1 << cache_bits) if cache_bits else 0
    green = _read_huffman(reader, 256 + 24 + cache_size)
    red = _read_huffman(reader, 256)
    blue = _read_huffman(reader, 256)
    alpha = _read_huffman(reader, 256)
    dist = _read_huffman(reader, 40)
    return _PrefixGroup(green, red, blue, alpha, dist)


def _ceil_div(a: int, b: int) -> int:
    return (a + b - 1) // b


def _decode_image_data(reader: _BitReader, width: int, height: int,
                       is_level0: bool) -> List[int]:
    if width <= 0 or height <= 0:
        raise ValueError("VP8L 图像尺寸无效")
    total = width * height

    cache_bits = 0
    if reader.read_bits(1):
        cache_bits = reader.read_bits(4)
        if not (1 <= cache_bits <= 11):
            raise ValueError(f"VP8L color_cache_code_bits 超出范围: {cache_bits}")
    cache_size = (1 << cache_bits) if cache_bits else 0
    cache = [0] * cache_size if cache_size else None
    cache_shift = 32 - cache_bits if cache_bits else 0

    meta_active = False
    prefix_bits = 0
    meta_w = 0
    entropy = None
    if is_level0 and reader.read_bits(1):
        meta_active = True
        prefix_bits = reader.read_bits(3) + 2
        meta_w = _ceil_div(width, 1 << prefix_bits)
        meta_h = _ceil_div(height, 1 << prefix_bits)
        entropy = _decode_image_data(reader, meta_w, meta_h, False)
        max_meta = 0
        for p in entropy:
            m = (p >> 8) & 0xFFFF
            if m > max_meta:
                max_meta = m
        group_count = max_meta + 1
        if group_count > 65536 or group_count * 5 > 24000:
            raise ValueError("VP8L 元前缀码组数量异常")
        groups = [_read_prefix_group(reader, cache_bits) for _ in range(group_count)]
    else:
        groups = [_read_prefix_group(reader, cache_bits)]

    pixels = [0] * total
    pos = 0
    pos_meta = 0
    if meta_active:
        # 预计算每个像素所属的 prefix group 索引，避免在热循环中重复取模/除法
        group_map = [0] * total
        idx = 0
        for y in range(height):
            row_idx = (y >> prefix_bits) * meta_w
            for x in range(width):
                gidx = (entropy[row_idx + (x >> prefix_bits)] >> 8) & 0xFFFF
                if gidx >= len(groups):
                    raise ValueError("VP8L 元前缀码索引越界")
                group_map[idx] = gidx
                idx += 1
    else:
        group_map = None

    while pos < total:
        group = groups[group_map[pos]] if group_map is not None else groups[0]
        s = group.green.read(reader)
        if s < 256:
            red = group.red.read(reader)
            blue = group.blue.read(reader)
            alpha = group.alpha.read(reader)
            argb = (alpha << 24) | (red << 16) | (s << 8) | blue
            pixels[pos] = argb
            pos += 1
            if cache is not None:
                cache[((0x1E35A7BD * argb) & 0xFFFFFFFF) >> cache_shift] = argb
        elif s < 280:
            length = _read_prefix_value(reader, s - 256)
            dist_sym = group.dist.read(reader)
            dist_code = _read_prefix_value(reader, dist_sym)
            if dist_code <= 120:
                dx, dy = _DISTANCE_MAP[dist_code - 1]
                dist = dx + dy * width
                if dist < 1:
                    dist = 1
            else:
                dist = dist_code - 120
            if dist < 1 or dist > pos:
                raise ValueError(f"VP8L LZ77 回溯距离越界: dist={dist}, pos={pos}")
            if pos + length > total:
                raise ValueError("VP8L LZ77 复制长度越过图像末尾")
            for _ in range(length):
                val = pixels[pos - dist]
                pixels[pos] = val
                pos += 1
                if cache is not None:
                    cache[((0x1E35A7BD * val) & 0xFFFFFFFF) >> cache_shift] = val
        else:
            idx_cache = s - 280
            if cache is None or idx_cache >= cache_size:
                raise ValueError("VP8L 颜色缓存索引越界")
            val = cache[idx_cache]
            pixels[pos] = val
            pos += 1
            if cache is not None:
                cache[((0x1E35A7BD * val) & 0xFFFFFFFF) >> cache_shift] = val
    return pixels


# --------------------------------------------------------------------------- #
# 可逆变换
# --------------------------------------------------------------------------- #
def _add_pixels(a: int, b: int) -> int:
    return (
        ((((a >> 24) + (b >> 24)) & 0xFF) << 24)
        | (((((a >> 16) & 0xFF) + ((b >> 16) & 0xFF)) & 0xFF) << 16)
        | (((((a >> 8) & 0xFF) + ((b >> 8) & 0xFF)) & 0xFF) << 8)
        | ((((a & 0xFF) + (b & 0xFF)) & 0xFF))
    )


def _avg2(a: int, b: int) -> int:
    return (
        (((a >> 24) + (b >> 24)) >> 1) << 24
        | ((((a >> 16) & 0xFF) + ((b >> 16) & 0xFF)) >> 1) << 16
        | ((((a >> 8) & 0xFF) + ((b >> 8) & 0xFF)) >> 1) << 8
        | (((a & 0xFF) + (b & 0xFF)) >> 1)
    )


def _clamp8(v: int) -> int:
    return 0 if v < 0 else 255 if v > 255 else v


def _clamp_add_sub_full(a: int, b: int, c: int) -> int:
    return (
        (_clamp8((a >> 24) + (b >> 24) - (c >> 24)) << 24)
        | (_clamp8(((a >> 16) & 0xFF) + ((b >> 16) & 0xFF) - ((c >> 16) & 0xFF)) << 16)
        | (_clamp8(((a >> 8) & 0xFF) + ((b >> 8) & 0xFF) - ((c >> 8) & 0xFF)) << 8)
        | _clamp8((a & 0xFF) + (b & 0xFF) - (c & 0xFF))
    )


def _clamp_add_sub_half(a: int, b: int) -> int:
    def one(av: int, bv: int) -> int:
        diff = av - bv
        half = diff // 2 if diff >= 0 else -((-diff) // 2)
        return _clamp8(av + half)

    return (
        (one(a >> 24, b >> 24) << 24)
        | (one((a >> 16) & 0xFF, (b >> 16) & 0xFF) << 16)
        | (one((a >> 8) & 0xFF, (b >> 8) & 0xFF) << 8)
        | one(a & 0xFF, b & 0xFF)
    )


def _select(l: int, t: int, tl: int) -> int:
    pa = (l >> 24) + (t >> 24) - (tl >> 24)
    pr = ((l >> 16) & 0xFF) + ((t >> 16) & 0xFF) - ((tl >> 16) & 0xFF)
    pg = ((l >> 8) & 0xFF) + ((t >> 8) & 0xFF) - ((tl >> 8) & 0xFF)
    pb = (l & 0xFF) + (t & 0xFF) - (tl & 0xFF)
    p_l = (abs(pa - (l >> 24)) + abs(pr - ((l >> 16) & 0xFF))
           + abs(pg - ((l >> 8) & 0xFF)) + abs(pb - (l & 0xFF)))
    p_t = (abs(pa - (t >> 24)) + abs(pr - ((t >> 16) & 0xFF))
           + abs(pg - ((t >> 8) & 0xFF)) + abs(pb - (t & 0xFF)))
    return l if p_l < p_t else t


def _predict(mode: int, l: int, t: int, tl: int, tr: int) -> int:
    if mode == 0:
        return 0xFF000000
    if mode == 1:
        return l
    if mode == 2:
        return t
    if mode == 3:
        return tr
    if mode == 4:
        return tl
    if mode == 5:
        return _avg2(_avg2(l, tr), t)
    if mode == 6:
        return _avg2(l, tl)
    if mode == 7:
        return _avg2(l, t)
    if mode == 8:
        return _avg2(tl, t)
    if mode == 9:
        return _avg2(t, tr)
    if mode == 10:
        return _avg2(_avg2(l, tl), _avg2(t, tr))
    if mode == 11:
        return _select(l, t, tl)
    if mode == 12:
        return _clamp_add_sub_full(l, t, tl)
    if mode == 13:
        return _clamp_add_sub_half(_avg2(l, t), tl)
    raise ValueError(f"VP8L 预测模式越界: {mode}")


def _inverse_predictor(pixels: List[int], width: int, height: int,
                       size_bits: int, timg: List[int]) -> None:
    tw = _ceil_div(width, 1 << size_bits)
    # 左上角固定预测为不透明黑色
    pixels[0] = _add_pixels(pixels[0], 0xFF000000)
    for y in range(height):
        block_row = (y >> size_bits) * tw
        for x in range(width):
            pos = y * width + x
            if x == 0 and y == 0:
                continue
            if y == 0:
                pred = pixels[pos - 1]
            elif x == 0:
                pred = pixels[pos - width]
            else:
                l = pixels[pos - 1]
                t = pixels[pos - width]
                tl = pixels[pos - width - 1]
                tr = pixels[pos - width + 1] if x + 1 < width else pixels[y * width]
                mode = (timg[block_row + (x >> size_bits)] >> 8) & 0xFF
                if mode > 13:
                    raise ValueError(f"VP8L 预测模式越界: {mode}")
                pred = _predict(mode, l, t, tl, tr)
            pixels[pos] = _add_pixels(pixels[pos], pred)


def _signed8(v: int) -> int:
    return v - 256 if v >= 128 else v


def _color_delta(t: int, c: int) -> int:
    return (_signed8(t) * _signed8(c)) >> 5


def _inverse_color(pixels: List[int], width: int, height: int,
                   size_bits: int, timg: List[int]) -> None:
    tw = _ceil_div(width, 1 << size_bits)
    for y in range(height):
        block_row = (y >> size_bits) * tw
        for x in range(width):
            pos = y * width + x
            argb = pixels[pos]
            a = (argb >> 24) & 0xFF
            r = (argb >> 16) & 0xFF
            g = (argb >> 8) & 0xFF
            b = argb & 0xFF
            cte = timg[block_row + (x >> size_bits)]
            red_to_blue = (cte >> 16) & 0xFF
            green_to_blue = (cte >> 8) & 0xFF
            green_to_red = cte & 0xFF
            new_red = (r + _color_delta(green_to_red, g)) & 0xFF
            new_blue = (b + _color_delta(green_to_blue, g)
                        + _color_delta(red_to_blue, new_red)) & 0xFF
            pixels[pos] = (a << 24) | (new_red << 16) | (g << 8) | new_blue


def _inverse_subtract_green(pixels: List[int]) -> None:
    for i, p in enumerate(pixels):
        a = (p >> 24) & 0xFF
        r = (p >> 16) & 0xFF
        g = (p >> 8) & 0xFF
        b = p & 0xFF
        pixels[i] = (a << 24) | (((r + g) & 0xFF) << 16) | (g << 8) | ((b + g) & 0xFF)


def _inverse_color_indexing(pixels: List[int], width: int, height: int,
                            width_bits: int, palette: List[int], out_width: int) -> List[int]:
    out = [0] * (out_width * height)
    if width_bits == 0:
        for y in range(height):
            src_row = y * width
            dst_row = y * out_width
            for x in range(out_width):
                if x >= width:
                    break
                p = pixels[src_row + x]
                idx = (p >> 8) & 0xFF
                out[dst_row + x] = palette[idx] if idx < len(palette) else 0
        return out
    bits_per_index = 8 >> width_bits
    mask = (1 << bits_per_index) - 1
    pack_shift = (1 << width_bits) - 1
    for y in range(height):
        src_row = y * width
        dst_row = y * out_width
        for x in range(out_width):
            p = pixels[src_row + (x >> width_bits)]
            g = (p >> 8) & 0xFF
            shift = (x & pack_shift) * bits_per_index
            idx = (g >> shift) & mask
            out[dst_row + x] = palette[idx] if idx < len(palette) else 0
    return out


# --------------------------------------------------------------------------- #
# 顶层 VP8L 解码
# --------------------------------------------------------------------------- #
def _read_transforms(reader: _BitReader, width: int, height: int):
    """读取并解码顶层变换列表；返回 (transforms, 变换后的打包宽度)。"""
    transforms = []
    cur_width = width
    seen = set()
    while reader.read_bits(1):
        ttype = reader.read_bits(2)
        if ttype in seen:
            raise ValueError("VP8L 同一变换类型重复出现")
        seen.add(ttype)
        if ttype in (0, 1):  # PREDICTOR / COLOR
            size_bits = reader.read_bits(3) + 2
            if size_bits > 9:
                raise ValueError("VP8L 变换块尺寸超过上限")
            tw = _ceil_div(cur_width, 1 << size_bits)
            th = _ceil_div(height, 1 << size_bits)
            timg = _decode_image_data(reader, tw, th, False)
            transforms.append((ttype, size_bits, timg))
        elif ttype == 2:  # SUBTRACT_GREEN
            transforms.append((2,))
        else:  # COLOR_INDEXING
            ncolors = reader.read_bits(8) + 1
            palette_raw = _decode_image_data(reader, ncolors, 1, False)
            palette = []
            acc = 0
            for p in palette_raw:
                acc = _add_pixels(acc, p)
                palette.append(acc)
            if ncolors <= 2:
                width_bits = 3
            elif ncolors <= 4:
                width_bits = 2
            elif ncolors <= 16:
                width_bits = 1
            else:
                width_bits = 0
            prev_width = cur_width
            transforms.append((3, width_bits, palette, prev_width))
            cur_width = _ceil_div(cur_width, 1 << width_bits)
    return transforms, cur_width


def _apply_inverse_transforms(pixels: List[int], packed_width: int, height: int,
                              transforms: list) -> List[int]:
    for tr in reversed(transforms):
        ttype = tr[0]
        if ttype == 0:
            _inverse_predictor(pixels, packed_width, height, tr[1], tr[2])
        elif ttype == 1:
            _inverse_color(pixels, packed_width, height, tr[1], tr[2])
        elif ttype == 2:
            _inverse_subtract_green(pixels)
        elif ttype == 3:
            _, width_bits, palette, out_width = tr
            pixels = _inverse_color_indexing(
                pixels, packed_width, height, width_bits, palette, out_width)
            packed_width = out_width
    return pixels


def decode_vp8l_image_stream(data: bytes, width: int, height: int) -> List[int]:
    """解码无维度头的 VP8L image-stream（ALPH 压缩块等）为扁平 ARGB 列表。"""
    if width <= 0 or height <= 0:
        raise ValueError("VP8L image-stream 尺寸无效")
    if width > 16384 or height > 16384:
        raise ValueError("VP8L image-stream 尺寸超出上限")
    reader = _BitReader(data, 0)
    transforms, packed_width = _read_transforms(reader, width, height)
    pixels = _decode_image_data(reader, packed_width, height, True)
    return _apply_inverse_transforms(pixels, packed_width, height, transforms)


def decode_vp8l_payload(payload: bytes) -> np.ndarray:
    """解码单个 VP8L chunk payload（含 0x2f 签名与 5 字节头）为 uint8 RGBA。"""
    pixels, width, height = decode_vp8l_to_argb(payload)
    arr = np.empty((height, width, 4), dtype=np.uint8)
    for i, p in enumerate(pixels):
        y, x = divmod(i, width)
        arr[y, x, 0] = (p >> 16) & 0xFF  # R
        arr[y, x, 1] = (p >> 8) & 0xFF   # G
        arr[y, x, 2] = p & 0xFF          # B
        arr[y, x, 3] = (p >> 24) & 0xFF  # A
    return arr


def decode_vp8l_to_argb(payload: bytes) -> Tuple[List[int], int, int]:
    """内部复用：返回扁平 ARGB uint32 列表与宽高（动画合成使用）。"""
    if len(payload) < 5 or payload[0] != 0x2F:
        raise ValueError("VP8L 签名无效")
    bits = int.from_bytes(payload[1:5], "little")
    width = (bits & 0x3FFF) + 1
    height = ((bits >> 14) & 0x3FFF) + 1
    version = (bits >> 29) & 0x7
    if version != 0:
        raise ValueError(f"VP8L version 必须为 0，实际为 {version}")
    reader = _BitReader(payload, 5)
    transforms, packed_width = _read_transforms(reader, width, height)
    pixels = _decode_image_data(reader, packed_width, height, True)
    pixels = _apply_inverse_transforms(pixels, packed_width, height, transforms)
    return pixels, width, height


# --------------------------------------------------------------------------- #
# 自研 VP8L 无损编码（固定 8-bit literal Huffman 码的合法基线编码器）
# --------------------------------------------------------------------------- #
class _BitWriter:
    """VP8L 的 LSB-first 位写入器（与 ``_BitReader`` 对称）。"""

    __slots__ = ("out", "buf", "nbits")

    def __init__(self):
        self.out = bytearray()
        self.buf = 0
        self.nbits = 0

    def write_bits(self, value: int, n: int) -> None:
        if n <= 0:
            return
        self.buf |= (int(value) & ((1 << n) - 1)) << self.nbits
        self.nbits += n
        while self.nbits >= 8:
            self.out.append(self.buf & 0xFF)
            self.buf >>= 8
            self.nbits -= 8

    def write_huffman_code(self, code: int, length: int) -> None:
        """Huffman 码按 canonical 码的 MSB-first 顺序写入（逐位落入 LSB-first 流）。"""
        for i in range(length - 1, -1, -1):
            self.write_bits((code >> i) & 1, 1)

    def finish(self) -> bytes:
        if self.nbits > 0:
            self.out.append(self.buf & 0xFF)
            self.buf = 0
            self.nbits = 0
        return bytes(self.out)


def _write_literal_huffman(writer: _BitWriter, alphabet_size: int) -> None:
    """写一个普通前缀码：符号 0..255 用 8-bit 满树码，其余符号长度 0。

    256 个 8-bit 码正好占满 2^15 码空间（256 * 2^7 = 2^15），是规范允许的
    完整 canonical 树；字面量因此无需额外长度压缩即可被任何合规 VP8L 解码器读取。
    """
    if alphabet_size < 256:
        raise ValueError("字面量前缀码字母表不能小于 256")
    writer.write_bits(0, 1)  # simple=0，使用普通前缀码
    # 码长字母表顺序前 12 项：[17,18,0,1,2,3,4,5,16,6,7,8]，覆盖符号 0 与 8
    writer.write_bits(8, 4)  # num_code_lengths = 4 + 8 = 12
    for i in range(12):
        sym = _CODE_LENGTH_ORDER[i]
        writer.write_bits(1 if sym in (0, 8) else 0, 3)
    writer.write_bits(0, 1)  # 不使用 max_symbol 截断
    # 码长 Huffman：符号 0 码字 0（长度 1），符号 8 码字 1（长度 1）
    for sym in range(alphabet_size):
        writer.write_huffman_code(1 if sym < 256 else 0, 1)


def _write_single_symbol_huffman(writer: _BitWriter, symbol: int) -> None:
    """写一个 simple 单符号前缀码（解码时不消耗比特）。"""
    writer.write_bits(1, 1)  # simple=1
    writer.write_bits(0, 1)  # num_symbols - 1 = 0
    if symbol < 16:
        writer.write_bits(0, 1)  # first_8 = 0，随后 1 bit 符号
        writer.write_bits(symbol, 1)
    else:
        writer.write_bits(1, 1)  # first_8 = 1，随后 8 bit 符号
        writer.write_bits(symbol, 8)


def _normalize_rgba_uint8(image) -> Tuple[np.ndarray, bool]:
    """把 HxW / HxWx1 / HxWx3 / HxWx4 图像规范为连续 uint8 RGBA 与是否含透明。"""
    arr = np.asarray(image)
    if arr.ndim == 2:
        arr = np.repeat(arr[:, :, None], 3, axis=2)
    if arr.ndim != 3 or arr.shape[2] not in (1, 3, 4):
        raise ValueError(f"VP8L 编码输入形状无效: {arr.shape}")
    if arr.shape[2] == 1:
        arr = np.repeat(arr, 3, axis=2)
    if arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ValueError("VP8L 编码输入尺寸为空")
    if arr.shape[0] > 16384 or arr.shape[1] > 16384:
        raise ValueError("VP8L 编码输入超过 16384 边长上限")
    if arr.dtype != np.uint8:
        if np.issubdtype(arr.dtype, np.floating):
            maxv = float(np.nanmax(arr)) if arr.size else 0.0
            if maxv <= 1.0:
                arr = arr * 255.0
            arr = np.rint(np.clip(arr, 0, 255))
        else:
            arr = np.clip(arr, 0, 255)
        arr = arr.astype(np.uint8)
    if arr.shape[2] == 3:
        alpha = np.full(arr.shape[:2] + (1,), 255, dtype=np.uint8)
        rgba = np.concatenate([arr, alpha], axis=2)
    else:
        rgba = arr
    has_alpha = bool(np.any(rgba[:, :, 3] != 255))
    return np.ascontiguousarray(rgba, dtype=np.uint8), has_alpha


def encode_vp8l_payload(image) -> bytes:
    """把图像编码为单个 VP8L chunk payload（0x2f 签名 + 4 字节维度/alpha/version 头 + 无损数据）。

    当前编码策略为合法但不做熵优化的基线：启用 SubtractGreen 可逆变换
    （绿通道不变，红/蓝各减去绿通道，利于灰阶与彩色残差压缩），不启用
    Predictor/Color 变换、颜色缓存、元前缀码或 LZ77；每个像素按 G/R'/B'/A
    四个 8-bit literal 码写入。
    输出可被本模块 ``decode_vp8l_payload``、``media.decode_webp_bytes`` 及
    合规 WebP 解码器无损还原。
    """
    rgba, has_alpha = _normalize_rgba_uint8(image)
    height, width = int(rgba.shape[0]), int(rgba.shape[1])
    writer = _BitWriter()
    writer.write_bits(0x2F, 8)
    header_bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    if has_alpha:
        header_bits |= 1 << 28  # alpha_is_used
    writer.write_bits(header_bits & 0xFF, 8)
    writer.write_bits((header_bits >> 8) & 0xFF, 8)
    writer.write_bits((header_bits >> 16) & 0xFF, 8)
    writer.write_bits((header_bits >> 24) & 0xFF, 8)
    # 变换列表：启用 SUBTRACT_GREEN（ttype=2），再以 0 结束
    writer.write_bits(1, 1)
    writer.write_bits(2, 2)  # SUBTRACT_GREEN
    writer.write_bits(0, 1)  # 变换列表结束
    writer.write_bits(0, 1)  # 无颜色缓存
    writer.write_bits(0, 1)  # 无元前缀码
    _write_literal_huffman(writer, 256 + 24)  # green：字面量 0..255 + 未用长度码
    _write_literal_huffman(writer, 256)       # red
    _write_literal_huffman(writer, 256)       # blue
    _write_literal_huffman(writer, 256)       # alpha
    _write_single_symbol_huffman(writer, 0)   # distance 单符号占位（不使用）
    flat = rgba.reshape(height * width, 4)
    for px in flat:
        g = int(px[1])
        r_res = (int(px[0]) - g) & 0xFF
        b_res = (int(px[2]) - g) & 0xFF
        writer.write_huffman_code(g, 8)        # G -> green 符号
        writer.write_huffman_code(r_res, 8)    # R-G -> red
        writer.write_huffman_code(b_res, 8)    # B-G -> blue
        writer.write_huffman_code(int(px[3]), 8)  # A -> alpha
    return writer.finish()


def encode_webp_lossless_bytes(image) -> bytes:
    """把图像编码为完整的静态 WebP（RIFF/WEBP + VP8L chunk，无损）。"""
    import struct
    payload = encode_vp8l_payload(image)
    pad = b"\x00" if len(payload) & 1 else b""
    body = (b"WEBP" + b"VP8L" + struct.pack("<I", len(payload))
            + payload + pad)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def save_webp_lossless(path: str, image) -> str:
    """把图像无损保存为 WebP 文件（纯自研 VP8L 编码路径）。"""
    data = encode_webp_lossless_bytes(image)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _webp_riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    import struct
    pad = b"\x00" if len(payload) & 1 else b""
    return fourcc + struct.pack("<I", len(payload)) + payload + pad


def encode_webp_animation_bytes(frames, durations=None, loop_count: int = 0,
                                background=(0, 0, 0, 0)) -> bytes:
    """把多帧图像编码为无损动画 WebP（RIFF/WEBP + VP8X + ANIM + ANMF/VP8L）。

    - 所有帧必须同尺寸；每帧用自研 VP8L 编码器编码，不含独立 ALPH chunk；
    - ANMF 以 ``no_blend=1`` 直接覆盖整幅画布、``dispose=0``，逐帧无损保留；
    - ``durations`` 为每帧毫秒时长（默认每帧 100ms），``loop_count=0`` 表示无限循环；
    - ``background`` 为 (R,G,B,A)，写入 ANIM 前按规范转成 B,G,R,A 字节序。
    """
    import struct
    frames = list(frames)
    if not frames:
        raise ValueError("动画至少需要 1 帧")
    normalized = []
    any_alpha = False
    for fr in frames:
        rgba, has_alpha = _normalize_rgba_uint8(fr)
        any_alpha = any_alpha or has_alpha
        normalized.append(rgba)
    height, width = normalized[0].shape[:2]
    for i, rgba in enumerate(normalized):
        if rgba.shape[:2] != (height, width):
            raise ValueError(
                f"动画第 {i} 帧尺寸 {rgba.shape[1]}x{rgba.shape[0]} 与首帧 {width}x{height} 不一致")
    if width > 16384 or height > 16384:
        raise ValueError("动画画布超过 16384 边长上限")
    if durations is None:
        durations = [100] * len(normalized)
    durations = [int(d) for d in durations]
    if len(durations) != len(normalized):
        raise ValueError("durations 数量必须与帧数一致")
    for d in durations:
        if d < 0 or d > 0xFFFFFF:
            raise ValueError(f"帧时长超出 uint24 范围: {d}")
    loop_count = int(loop_count)
    if not (0 <= loop_count <= 0xFFFF):
        raise ValueError(f"循环次数超出 uint16 范围: {loop_count}")
    if len(background) != 4:
        raise ValueError("background 必须是 (R,G,B,A)")
    bg = [int(v) for v in background]
    if any(v < 0 or v > 255 for v in bg):
        raise ValueError("background 通道值必须在 0..255")

    flags = 0x02 | (0x10 if any_alpha else 0x00)  # Animation | Alpha
    vp8x = (bytes([flags, 0, 0, 0])
            + (width - 1).to_bytes(3, "little")
            + (height - 1).to_bytes(3, "little"))
    anim = bytes([bg[2], bg[1], bg[0], bg[3]]) + struct.pack("<H", loop_count)
    body = bytearray(b"WEBP")
    body += _webp_riff_chunk(b"VP8X", vp8x)
    body += _webp_riff_chunk(b"ANIM", anim)
    for rgba, duration in zip(normalized, durations):
        payload = encode_vp8l_payload(rgba)
        frame_header = (
            (0).to_bytes(3, "little")            # Frame X / 2
            + (0).to_bytes(3, "little")          # Frame Y / 2
            + (width - 1).to_bytes(3, "little")  # Frame Width - 1
            + (height - 1).to_bytes(3, "little") # Frame Height - 1
            + int(duration).to_bytes(3, "little")
            + bytes([0x02])                      # blending=no_blend, dispose=0
        )
        frame_data = frame_header + _webp_riff_chunk(b"VP8L", payload)
        body += _webp_riff_chunk(b"ANMF", frame_data)
    return b"RIFF" + struct.pack("<I", len(body)) + bytes(body)


def save_webp_animation(path: str, frames, durations=None, loop_count: int = 0,
                        background=(0, 0, 0, 0)) -> str:
    """把多帧图像无损保存为动画 WebP 文件（纯自研 VP8L/RIFF 编码路径）。"""
    data = encode_webp_animation_bytes(
        frames, durations=durations, loop_count=loop_count, background=background)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)