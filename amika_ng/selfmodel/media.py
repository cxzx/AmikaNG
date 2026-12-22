"""Amika 自研原始媒体解码：纯 NumPy/标准库读取 PNG/BMP/PNM/GIF/JPEG 与 WAV，并提取 mel 特征。

不依赖 Pillow / OpenCV / librosa / torchaudio；输出直接对齐自研多模态主核心：
  * 图像 -> float64 (H, W, C) 值域 [0,1] 或 [-1,1]；
  * 音频 -> float64 (T, n_mels) 对数 mel 特征，可直接送入 AudioEncoder；
  * GIF -> 多帧 RGBA uint8，支持动画逐帧解码与自研 GIF 编码保存（VideoDecoder 输出可直接落盘）。
"""
from __future__ import annotations

import builtins
import struct
import wave
import zlib
from typing import Optional, Tuple

import numpy as np

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _optional_module(name: str):
    """经 builtins.__import__ 延迟加载可选模块，兼容导入拦截/测试桩。"""
    parts = name.split(".")
    mod = builtins.__import__(name, globals(), None, ["*"] if len(parts) > 1 else [], 0)
    if getattr(mod, "__name__", "") == name:
        return mod
    for part in parts[1:]:
        mod = getattr(mod, part)
    return mod


# --------------------------------------------------------------------------- #
# 基础图像工具
# --------------------------------------------------------------------------- #
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_bytes(data: bytes) -> np.ndarray:
    """解码 8-bit 非隔行 PNG（灰度/RGB/RGBA/灰度+alpha），返回 uint8 (H,W,C)。"""
    if not data.startswith(_PNG_SIG):
        raise ValueError("不是 PNG 文件")
    pos = 8
    width = height = bit_depth = color_type = interlace = None
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if width is None or height is None:
        raise ValueError("PNG 缺少 IHDR")
    if bit_depth != 8 or interlace != 0:
        raise ValueError(f"仅支持 8-bit 非隔行 PNG（当前 bit_depth={bit_depth}, interlace={interlace}）")
    channels_map = {0: 1, 2: 3, 4: 2, 6: 4}
    if color_type not in channels_map:
        raise ValueError(f"不支持的 PNG color_type={color_type}")
    channels = channels_map[color_type]
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    if len(raw) < (stride + 1) * height:
        raise ValueError("PNG IDAT 数据长度不足")
    out = np.zeros((height, stride), dtype=np.uint8)
    prev = bytearray(stride)
    off = 0
    for y in range(height):
        ftype = raw[off]
        off += 1
        line = bytearray(raw[off:off + stride])
        off += stride
        if ftype == 1:  # Sub
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = prev[i]
                upleft = prev[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(left, up, upleft)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"未知 PNG 滤波器类型: {ftype}")
        out[y] = np.frombuffer(bytes(line), dtype=np.uint8)
        prev = line
    return out.reshape(height, width, channels)


def save_png(path: str, image: np.ndarray) -> str:
    """保存 uint8/float 图像为 PNG（支持灰度/RGB/RGBA）；float 默认 [0,1]。"""
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        arr = np.clip(arr.astype(np.float64) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = arr[:, :, None]
    h, w, c = arr.shape
    color_type = {1: 0, 2: 4, 3: 2, 4: 6}[c]
    rows = b"".join(b"\x00" + arr[y].tobytes() for y in range(h))

    def chunk(ctype: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + ctype + payload
                + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))

    png = _PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
    return str(path)


def decode_bmp_bytes(data: bytes) -> np.ndarray:
    """解码未压缩 24/32-bit BMP，返回 uint8 (H,W,C)。"""
    if data[:2] != b"BM":
        raise ValueError("不是 BMP 文件")
    offset = struct.unpack("<I", data[10:14])[0]
    width = struct.unpack("<i", data[18:22])[0]
    height_raw = struct.unpack("<i", data[22:26])[0]
    bpp = struct.unpack("<H", data[28:30])[0]
    compression = struct.unpack("<I", data[30:34])[0]
    if bpp not in (24, 32) or compression != 0:
        raise ValueError(f"仅支持未压缩 24/32-bit BMP（当前 bpp={bpp}, compression={compression}）")
    top_down = height_raw < 0
    height = abs(height_raw)
    bytes_pp = bpp // 8
    row_size = ((width * bytes_pp + 3) // 4) * 4
    rows = np.frombuffer(data, dtype=np.uint8, count=row_size * height, offset=offset)
    rows = rows.reshape(height, row_size)[:, :width * bytes_pp].reshape(height, width, bytes_pp)
    if not top_down:
        rows = rows[::-1]
    rgb = rows[:, :, :3][:, :, ::-1]  # BGR -> RGB
    return np.ascontiguousarray(rgb)


def decode_pnm_bytes(data: bytes) -> np.ndarray:
    """解码二进制 PGM(P5)/PPM(P6)。"""
    tokens = []
    i = 0
    while len(tokens) < 4 and i < len(data):
        while i < len(data) and data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b"#":
            while i < len(data) and data[i:i + 1] != b"\n":
                i += 1
            continue
        j = i
        while j < len(data) and not data[j:j + 1].isspace():
            j += 1
        tokens.append(data[i:j].decode("ascii"))
        i = j
    magic, w_s, h_s, max_s = tokens[:4]
    if magic not in ("P5", "P6"):
        raise ValueError(f"仅支持 P5/P6 PNM，当前 {magic}")
    w, h, maxv = int(w_s), int(h_s), int(max_s)
    if maxv > 255:
        raise ValueError("仅支持 8-bit PNM")
    i += 1  # 跳过头后单个空白
    c = 1 if magic == "P5" else 3
    arr = np.frombuffer(data, dtype=np.uint8, count=w * h * c, offset=i).reshape(h, w, c)
    return arr


_JPEG_ZIGZAG = np.array([
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
], dtype=np.int64)


def _jpeg_idct_matrix() -> np.ndarray:
    m = np.zeros((8, 8), dtype=np.float64)
    for x in range(8):
        for u in range(8):
            c = 1.0 / np.sqrt(2.0) if u == 0 else 1.0
            m[x, u] = 0.5 * c * np.cos((2 * x + 1) * u * np.pi / 16.0)
    return m


_JPEG_IDCT_M = _jpeg_idct_matrix()


class _JpegBitReader:
    def __init__(self, data: bytes, pos: int) -> None:
        self.data, self.pos = data, pos
        self.buf, self.cnt = 0, 0

    def _byte(self) -> int:
        if self.pos >= len(self.data):
            return 0
        b = self.data[self.pos]
        self.pos += 1
        if b == 0xFF:
            if self.pos < len(self.data) and self.data[self.pos] == 0x00:
                self.pos += 1
                return 0xFF
            self.pos -= 1  # 保留标记，交给重启/结束逻辑处理
            return 0
        return b

    def read_bit(self) -> int:
        if self.cnt == 0:
            self.buf = self._byte()
            self.cnt = 8
        self.cnt -= 1
        return (self.buf >> self.cnt) & 1

    def read_bits(self, n: int) -> int:
        v = 0
        for _ in range(int(n)):
            v = (v << 1) | self.read_bit()
        return v

    def align(self) -> None:
        self.buf, self.cnt = 0, 0


def _jpeg_huff_table(counts, symbols) -> dict:
    table = {}
    code = 0
    k = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            table[(length, code)] = symbols[k]
            code += 1
            k += 1
        code <<= 1
    return table


def _jpeg_decode_huff(reader: _JpegBitReader, table: dict) -> int:
    code = 0
    for length in range(1, 17):
        code = (code << 1) | reader.read_bit()
        sym = table.get((length, code))
        if sym is not None:
            return int(sym)
    raise ValueError("JPEG Huffman 解码失败")


def _jpeg_receive_extend(reader: _JpegBitReader, n: int) -> int:
    if n == 0:
        return 0
    v = reader.read_bits(n)
    if v < (1 << (n - 1)):
        v -= (1 << n) - 1
    return v


def _jpeg_progressive_init(frame: dict) -> dict:
    width, height = int(frame["width"]), int(frame["height"])
    comps = frame["components"]
    max_h = max(c["h"] for c in comps)
    max_v = max(c["v"] for c in comps)
    mcus_x = (width + max_h * 8 - 1) // (max_h * 8)
    mcus_y = (height + max_v * 8 - 1) // (max_v * 8)
    coeffs = {}
    for c in comps:
        comp_w = (width * c["h"] + max_h - 1) // max_h
        comp_h = (height * c["v"] + max_v - 1) // max_v
        bw = max(mcus_x * c["h"], (comp_w + 7) // 8)
        bh = max(mcus_y * c["v"], (comp_h + 7) // 8)
        coeffs[c["id"]] = np.zeros((bh, bw, 64), dtype=np.int32)
    return {
        "coeffs": coeffs,
        "dc_pred": {c["id"]: 0 for c in comps},
        "eobrun": 0,
        "scans": 0,
    }


def _jpeg_progressive_scan(data: bytes, pos: int, frame: dict,
                           scan_comps: list, ss: int, se: int,
                           ah: int, al: int, dc_tables: dict,
                           ac_tables: dict, restart_interval: int,
                           state: dict) -> int:
    """解码单个渐进式 JPEG 扫描，更新系数状态并返回下一个标记位置。"""
    if not (0 <= ss <= se <= 63):
        raise ValueError(f"渐进式 JPEG 扫描参数非法 Ss={ss} Se={se}")
    if ah != 0 and al != ah - 1:
        raise ValueError(f"渐进式 JPEG 逐次逼近参数非法 Ah={ah} Al={al}")
    comps = frame["components"]
    comp_by_id = {c["id"]: c for c in comps}
    width, height = int(frame["width"]), int(frame["height"])
    max_h = max(c["h"] for c in comps)
    max_v = max(c["v"] for c in comps)
    mcus_x = (width + max_h * 8 - 1) // (max_h * 8)
    mcus_y = (height + max_v * 8 - 1) // (max_v * 8)
    scan_map = {s["id"]: s for s in scan_comps}
    for s in scan_comps:
        if s["id"] not in comp_by_id:
            raise ValueError(f"渐进式 JPEG 扫描引用了未知组件 id={s['id']}")
    interleaved = len(scan_comps) > 1
    if interleaved and not (ss == 0 and se == 0):
        raise ValueError("渐进式 JPEG 多组件交错扫描只允许 DC 扫描")
    if ss == 0 and se == 0:
        is_dc = True
        is_ac = False
    else:
        is_dc = False
        is_ac = True
        if ss < 1:
            raise ValueError("渐进式 JPEG AC 扫描 Ss 必须 >= 1")
        if interleaved:
            raise ValueError("渐进式 JPEG AC 扫描只能单组件")
    reader = _JpegBitReader(data, pos)
    state["eobrun"] = 0
    for c in comps:
        state["dc_pred"][c["id"]] = 0

    def need_table(tables: dict, tid: int, kind: str) -> dict:
        if tid not in tables:
            raise ValueError(f"渐进式 JPEG 缺少 {kind} Huffman 表 id={tid}")
        return tables[tid]

    def ac_first(block: np.ndarray, ac_table: dict) -> None:
        if state["eobrun"] > 0:
            state["eobrun"] -= 1
            return
        k = ss
        while k <= se:
            rs = _jpeg_decode_huff(reader, ac_table)
            r, s = rs >> 4, rs & 0xF
            if s == 0:
                if r == 15:
                    k += 16
                    continue
                eob = (1 << r) + (reader.read_bits(r) if r else 0)
                state["eobrun"] = eob - 1
                return
            k += r
            if k > se:
                raise ValueError("渐进式 JPEG AC 系数越界")
            block[k] = _jpeg_receive_extend(reader, s) << al
            k += 1

    def ac_refine(block: np.ndarray, ac_table: dict) -> None:
        p1 = 1 << al
        if state["eobrun"] > 0:
            state["eobrun"] -= 1
            for kk in range(ss, se + 1):
                coef = int(block[kk])
                if coef != 0 and reader.read_bit():
                    block[kk] = coef + p1 if coef > 0 else coef - p1
            return
        k = ss
        while k <= se:
            rs = _jpeg_decode_huff(reader, ac_table)
            r, s = rs >> 4, rs & 0xF
            val = 0
            if s == 1:
                val = p1 if reader.read_bit() else -p1
            elif s == 0:
                if r != 15:
                    eob = (1 << r) + (reader.read_bits(r) if r else 0)
                    state["eobrun"] = eob - 1
                    while k <= se:
                        coef = int(block[k])
                        if coef != 0 and reader.read_bit():
                            block[k] = coef + p1 if coef > 0 else coef - p1
                        k += 1
                    return
                # 0xF0: ZRL，跳过 16 个零系数
            else:
                raise ValueError(f"渐进式 JPEG AC 细化扫描非法幅值类别 s={s}")
            while k <= se:
                coef = int(block[k])
                if coef != 0:
                    if reader.read_bit():
                        block[k] = coef + p1 if coef > 0 else coef - p1
                    k += 1
                else:
                    r -= 1
                    if r < 0:
                        if s == 1:
                            block[k] = val
                        k += 1
                        break
                    k += 1

    def process_block(cid: int, bx: int, by: int, td: int, ta: int) -> None:
        coeff = state["coeffs"][cid]
        if by >= coeff.shape[0] or bx >= coeff.shape[1]:
            raise ValueError("渐进式 JPEG 块坐标越界")
        block = coeff[by, bx]
        if is_dc:
            if ah == 0:
                table = need_table(dc_tables, td, "DC")
                t = _jpeg_decode_huff(reader, table)
                diff = _jpeg_receive_extend(reader, t)
                state["dc_pred"][cid] += diff
                block[0] = state["dc_pred"][cid] << al
            else:
                if reader.read_bit():
                    block[0] |= (1 << al)
        else:
            table = need_table(ac_tables, ta, "AC")
            if ah == 0:
                ac_first(block, table)
            else:
                ac_refine(block, table)

    mcu_count = 0

    def handle_restart() -> None:
        nonlocal mcu_count
        if restart_interval and mcu_count > 0 and mcu_count % restart_interval == 0:
            reader.align()
            if (reader.pos + 1 < len(data) and data[reader.pos] == 0xFF
                    and 0xD0 <= data[reader.pos + 1] <= 0xD7):
                reader.pos += 2
            for c in comps:
                state["dc_pred"][c["id"]] = 0
            state["eobrun"] = 0

    if interleaved:
        for my in range(mcus_y):
            for mx in range(mcus_x):
                handle_restart()
                for c in comps:
                    s = scan_map.get(c["id"])
                    if s is None:
                        raise ValueError("渐进式 JPEG 交错扫描未包含帧组件")
                    for v in range(c["v"]):
                        for h in range(c["h"]):
                            process_block(c["id"], mx * c["h"] + h,
                                          my * c["v"] + v, s["td"], s["ta"])
                mcu_count += 1
    else:
        s = scan_comps[0]
        c = comp_by_id[s["id"]]
        cw = (width * c["h"] + max_h - 1) // max_h
        ch = (height * c["v"] + max_v - 1) // max_v
        bw, bh = (cw + 7) // 8, (ch + 7) // 8
        for by in range(bh):
            for bx in range(bw):
                handle_restart()
                process_block(c["id"], bx, by, s["td"], s["ta"])
                mcu_count += 1

    reader.align()
    state["scans"] = state.get("scans", 0) + 1
    return reader.pos


def _jpeg_progressive_reconstruct(frame: dict, state: dict,
                                  qtables: dict, adobe_transform) -> np.ndarray:
    width, height = int(frame["width"]), int(frame["height"])
    comps = frame["components"]
    max_h = max(c["h"] for c in comps)
    max_v = max(c["v"] for c in comps)
    M = _JPEG_IDCT_M
    planes = {}
    for c in comps:
        qt = qtables.get(c["tq"])
        if qt is None:
            raise ValueError(f"渐进式 JPEG 缺少量化表 id={c['tq']}")
        coeff = state["coeffs"][c["id"]].astype(np.float64)
        bh, bw, _ = coeff.shape
        deq = coeff * qt[None, None, :]
        nat = np.empty_like(deq)
        nat[..., _JPEG_ZIGZAG] = deq
        blocks = nat.reshape(bh, bw, 8, 8)
        tmp = np.einsum("ij,abjk->abik", M, blocks)
        spatial_blocks = np.einsum("abik,lk->abil", tmp, M) + 128.0
        planes[c["id"]] = spatial_blocks.transpose(0, 2, 1, 3).reshape(bh * 8, bw * 8)

    def full_plane(cid: int) -> np.ndarray:
        c = comps_by_id[cid]
        cw = max(1, (width * c["h"] + max_h - 1) // max_h)
        ch = max(1, (height * c["v"] + max_v - 1) // max_v)
        raw = planes[cid][:ch, :cw]
        if cw == width and ch == height:
            return raw
        ys = np.minimum((np.arange(height) * ch) // height, ch - 1)
        xs = np.minimum((np.arange(width) * cw) // width, cw - 1)
        return raw[ys][:, xs]

    comps_by_id = {c["id"]: c for c in comps}
    if len(comps) == 1:
        gray = np.clip(full_plane(comps[0]["id"]) + 0.5, 0, 255).astype(np.uint8)
        return gray[:, :, None]
    p0, p1, p2 = [full_plane(c["id"]) for c in comps]
    ids = [c["id"] for c in comps]
    direct_rgb = ids == [ord("R"), ord("G"), ord("B")] or (adobe_transform == 0 and ids == [1, 2, 3])
    if direct_rgb:
        rgb = np.stack([p0, p1, p2], axis=-1)
    else:
        y, cb, cr = p0, p1 - 128.0, p2 - 128.0
        r = y + 1.402 * cr
        g = y - 0.344136 * cb - 0.714136 * cr
        b = y + 1.772 * cb
        rgb = np.stack([r, g, b], axis=-1)
    return np.clip(rgb + 0.5, 0, 255).astype(np.uint8)


def decode_jpeg_bytes(data: bytes) -> np.ndarray:
    """解码 JPEG：支持基线 SOF0/SOF1 以及渐进式 SOF2（8-bit，灰度/YCbCr/RGB，常见色度采样）。"""
    if data[:2] != b"\xff\xd8":
        raise ValueError("不是 JPEG 文件")
    pos = 2
    qtables = {}
    dc_tables, ac_tables = {}, {}
    frame = None
    restart_interval = 0
    adobe_transform = None
    scan_info = None
    progressive_state = None
    saw_eoi = False
    while pos < len(data):
        while pos < len(data) and data[pos] != 0xFF:
            pos += 1
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            saw_eoi = True
            break
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > len(data):
            break
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        seg = data[pos + 2:pos + seglen]
        pos += seglen
        if marker == 0xDB:  # DQT
            i = 0
            while i < len(seg):
                pq_tq = seg[i]
                i += 1
                pq, tq = (pq_tq >> 4) & 0xF, pq_tq & 0xF
                if pq == 0:
                    table = np.frombuffer(seg, dtype=np.uint8, count=64, offset=i).astype(np.float64)
                    i += 64
                else:
                    table = np.frombuffer(seg, dtype=">u2", count=64, offset=i).astype(np.float64)
                    i += 128
                qtables[tq] = table
        elif marker in (0xC0, 0xC1, 0xC2):  # SOF0/SOF1 基线, SOF2 渐进式
            precision, height, width, ncomp = struct.unpack(">BHHB", seg[:6])
            if precision != 8:
                raise ValueError(f"仅支持 8-bit JPEG（当前 precision={precision}）")
            comps = []
            j = 6
            for _ in range(ncomp):
                cid, hv, tq = seg[j], seg[j + 1], seg[j + 2]
                comps.append({"id": cid, "h": (hv >> 4) & 0xF, "v": hv & 0xF, "tq": tq})
                j += 3
            frame = {"width": width, "height": height, "components": comps,
                     "ncomp": ncomp, "progressive": marker == 0xC2}
        elif marker == 0xC4:  # DHT
            i = 0
            while i < len(seg):
                tc_th = seg[i]
                tc, th = (tc_th >> 4) & 0xF, tc_th & 0xF
                counts = list(seg[i + 1:i + 17])
                i += 17
                total = sum(counts)
                symbols = list(seg[i:i + total])
                i += total
                table = _jpeg_huff_table(counts, symbols)
                if tc == 0:
                    dc_tables[th] = table
                else:
                    ac_tables[th] = table
        elif marker == 0xDD:  # DRI
            restart_interval = struct.unpack(">H", seg[:2])[0]
        elif marker == 0xEE and seg[:5] == b"Adobe":
            if len(seg) >= 12:
                adobe_transform = seg[11]
        elif marker == 0xDA:  # SOS
            if frame is None:
                raise ValueError("JPEG SOS 出现在 SOF 之前")
            if len(seg) < 4:
                raise ValueError("JPEG SOS 段过短")
            ns = seg[0]
            scan = []
            j = 1
            for _ in range(ns):
                cs, tdta = seg[j], seg[j + 1]
                scan.append({"id": cs, "td": (tdta >> 4) & 0xF, "ta": tdta & 0xF})
                j += 2
            if frame.get("progressive"):
                if len(seg) < 1 + 2 * ns + 3:
                    raise ValueError("渐进式 JPEG SOS 段过短")
                ss, se, ahal = seg[j], seg[j + 1], seg[j + 2]
                ah, al = (ahal >> 4) & 0xF, ahal & 0xF
                if progressive_state is None:
                    progressive_state = _jpeg_progressive_init(frame)
                pos = _jpeg_progressive_scan(
                    data, pos, frame, scan, ss, se, ah, al,
                    dc_tables, ac_tables, restart_interval, progressive_state)
            else:
                scan_info = {"components": scan, "pos": pos}
                break
    if frame is None:
        raise ValueError("JPEG 缺少 SOF")
    if frame.get("progressive"):
        if progressive_state is None:
            raise ValueError("渐进式 JPEG 缺少 SOS 扫描")
        if not saw_eoi:
            raise ValueError("渐进式 JPEG 数据不完整（缺少 EOI 标记或扫描被截断）")
        height, width = int(frame["height"]), int(frame["width"])
        return _jpeg_progressive_reconstruct(frame, progressive_state, qtables, adobe_transform)
    if scan_info is None:
        raise ValueError("JPEG 缺少 SOS")
    width, height = int(frame["width"]), int(frame["height"])
    comps = frame["components"]
    if frame["ncomp"] not in (1, 3):
        raise ValueError(f"仅支持 1 或 3 通道 JPEG（当前 {frame['ncomp']}）")
    comp_by_id = {c["id"]: c for c in comps}
    max_h = max(c["h"] for c in comps)
    max_v = max(c["v"] for c in comps)
    scan_comps = scan_info["components"]
    interleaved = len(scan_comps) > 1
    mcu_w, mcu_h = max_h * 8, max_v * 8
    mcus_x = (width + mcu_w - 1) // mcu_w
    mcus_y = (height + mcu_h - 1) // mcu_h

    planes = {}
    for c in comps:
        if interleaved:
            bw = mcus_x * c["h"]
            bh = mcus_y * c["v"]
        else:
            cw = (width * c["h"] + max_h - 1) // max_h
            ch = (height * c["v"] + max_v - 1) // max_v
            bw = (cw + 7) // 8
            bh = (ch + 7) // 8
        planes[c["id"]] = np.zeros((bh * 8, bw * 8), dtype=np.float64)

    reader = _JpegBitReader(data, scan_info["pos"])
    dc_pred = {c["id"]: 0 for c in comps}

    def decode_one_block(cid: int, bx: int, by: int, td: int, ta: int) -> None:
        c = comp_by_id[cid]
        qt = qtables[c["tq"]]
        dct = np.zeros(64, dtype=np.float64)
        t = _jpeg_decode_huff(reader, dc_tables[td])
        diff = _jpeg_receive_extend(reader, t)
        dc_pred[cid] += diff
        dct[0] = dc_pred[cid] * qt[0]
        k = 1
        ac = ac_tables[ta]
        while k < 64:
            rs = _jpeg_decode_huff(reader, ac)
            r, s = rs >> 4, rs & 0xF
            if s == 0:
                if r == 15:
                    k += 16
                    continue
                break
            k += r
            if k >= 64:
                break
            dct[k] = _jpeg_receive_extend(reader, s) * qt[k]
            k += 1
        flat = np.zeros(64, dtype=np.float64)
        flat[_JPEG_ZIGZAG] = dct
        block = flat.reshape(8, 8)
        spatial = _JPEG_IDCT_M @ block @ _JPEG_IDCT_M.T + 128.0
        planes[cid][by * 8:by * 8 + 8, bx * 8:bx * 8 + 8] = spatial

    if interleaved:
        mcu_count = 0
        scan_map = {s["id"]: s for s in scan_comps}
        for my in range(mcus_y):
            for mx in range(mcus_x):
                if restart_interval and mcu_count > 0 and mcu_count % restart_interval == 0:
                    reader.align()
                    if reader.pos + 1 < len(data) and data[reader.pos] == 0xFF and 0xD0 <= data[reader.pos + 1] <= 0xD7:
                        reader.pos += 2
                    for cid in dc_pred:
                        dc_pred[cid] = 0
                for c in comps:
                    s = scan_map.get(c["id"])
                    if s is None:
                        raise ValueError("JPEG 扫描未包含帧组件")
                    for v in range(c["v"]):
                        for h in range(c["h"]):
                            decode_one_block(c["id"], mx * c["h"] + h, my * c["v"] + v, s["td"], s["ta"])
                mcu_count += 1
    else:
        s = scan_comps[0]
        c = comp_by_id[s["id"]]
        cw = (width * c["h"] + max_h - 1) // max_h
        ch = (height * c["v"] + max_v - 1) // max_v
        bw, bh = (cw + 7) // 8, (ch + 7) // 8
        mcu_count = 0
        for by in range(bh):
            for bx in range(bw):
                if restart_interval and mcu_count > 0 and mcu_count % restart_interval == 0:
                    reader.align()
                    if reader.pos + 1 < len(data) and data[reader.pos] == 0xFF and 0xD0 <= data[reader.pos + 1] <= 0xD7:
                        reader.pos += 2
                    dc_pred[c["id"]] = 0
                decode_one_block(c["id"], bx, by, s["td"], s["ta"])
                mcu_count += 1

    def full_plane(cid: int) -> np.ndarray:
        c = comp_by_id[cid]
        cw = max(1, (width * c["h"] + max_h - 1) // max_h)
        ch = max(1, (height * c["v"] + max_v - 1) // max_v)
        raw = planes[cid][:ch, :cw]
        if cw == width and ch == height:
            return raw
        ys = np.minimum((np.arange(height) * ch) // height, ch - 1)
        xs = np.minimum((np.arange(width) * cw) // width, cw - 1)
        return raw[ys][:, xs]

    if len(comps) == 1:
        gray = np.clip(full_plane(comps[0]["id"]) + 0.5, 0, 255).astype(np.uint8)
        return gray[:, :, None]
    p0, p1, p2 = [full_plane(c["id"]) for c in comps]
    ids = [c["id"] for c in comps]
    direct_rgb = ids == [ord("R"), ord("G"), ord("B")] or (adobe_transform == 0 and ids == [1, 2, 3])
    if direct_rgb:
        rgb = np.stack([p0, p1, p2], axis=-1)
    else:
        y, cb, cr = p0, p1 - 128.0, p2 - 128.0
        r = y + 1.402 * cr
        g = y - 0.344136 * cb - 0.714136 * cr
        b = y + 1.772 * cb
        rgb = np.stack([r, g, b], axis=-1)
    return np.clip(rgb + 0.5, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------- #
# WebP（纯标准库解析 RIFF 容器；VP8L 像素纯 NumPy 自研，VP8 有损可选 Pillow）
# --------------------------------------------------------------------------- #
def webp_backend_status() -> dict:
    """返回 WebP 能力状态：VP8L 像素解码纯 NumPy/标准库自研，VP8 有损依赖可选 Pillow。"""
    available = False
    version = None
    try:
        PIL = _optional_module("PIL")
        features = _optional_module("PIL.features")
        available = bool(features.check("webp"))
        version = getattr(PIL, "__version__", None)
    except Exception:
        available = False
    return {
        "riff_parser": True,
        "pure_numpy_vp8l_decoder": True,
        "pure_numpy_vp8l_encoder": True,
        "pure_numpy_vp8l_animation_encoder": True,
        "vp8l_encoder_mode": "literal8_subtract_green",
        "pure_numpy_vp8_decoder": False,
        "pure_numpy_alph_decoder": True,
        "pure_numpy_animation_compositor": True,
        "pixel_decoder": "numpy_vp8l+pillow" if available else "numpy_vp8l",
        "pillow_webp": available,
        "pillow_version": version,
        "supported_pixel_codecs": ["VP8L"] + (["VP8"] if available else []),
        "supported_alpha_chunk": "raw+vp8l_image_stream",
        "supported_animation_codecs": ["VP8L"] + (["mixed/VP8"] if available else []),
    }


def _webp_chunks(data: bytes) -> list:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("不是 WebP（RIFF/WEBP）文件")
    riff_size = struct.unpack("<I", data[4:8])[0]
    declared_end = 8 + riff_size
    if declared_end > len(data):
        raise ValueError(f"WebP RIFF 长度越界：声明 {declared_end}，实际 {len(data)}")
    end = min(declared_end, len(data))
    pos = 12
    chunks = []
    while pos + 8 <= end:
        fourcc = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        start, stop = pos + 8, pos + 8 + size
        if stop > len(data):
            raise ValueError("WebP chunk 长度越界")
        chunks.append((fourcc, start, stop))
        pos = stop + (size & 1)
    if not chunks:
        raise ValueError("WebP 不包含任何 chunk")
    return chunks


def probe_webp_bytes(data: bytes) -> dict:
    """仅用标准库解析 WebP 容器元数据（不依赖 Pillow，不解码像素）。"""
    chunks = _webp_chunks(data)
    info = {
        "width": 0, "height": 0, "has_alpha": False, "animated": False,
        "codec": "unknown", "chunks": [],
        "canvas_source": "none",
    }
    for fourcc, start, stop in chunks:
        info["chunks"].append(fourcc.decode("ascii", "replace"))
        payload = data[start:stop]
        if fourcc == b"VP8X" and len(payload) >= 10:
            flags = payload[0]
            info["has_alpha"] = bool(flags & 0x10)
            info["animated"] = bool(flags & 0x02)
            info["width"] = 1 + int.from_bytes(payload[4:7], "little")
            info["height"] = 1 + int.from_bytes(payload[7:10], "little")
            info["canvas_source"] = "VP8X"
        elif fourcc == b"VP8 " and len(payload) >= 10:
            info["codec"] = "VP8"
            if payload[3:6] == b"\x9d\x01\x2a":
                w = int.from_bytes(payload[6:8], "little") & 0x3FFF
                h = int.from_bytes(payload[8:10], "little") & 0x3FFF
                if info["width"] == 0:
                    info["width"], info["height"] = w, h
                    info["canvas_source"] = "VP8"
        elif fourcc == b"VP8L" and len(payload) >= 5:
            info["codec"] = "VP8L"
            if payload[0] != 0x2F:
                raise ValueError("VP8L 签名无效")
            bits = int.from_bytes(payload[1:5], "little")
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            info["has_alpha"] = bool((bits >> 28) & 1) or info["has_alpha"]
            if info["width"] == 0:
                info["width"], info["height"] = w, h
                info["canvas_source"] = "VP8L"
        elif fourcc == b"ANIM":
            info["animated"] = True
    if info["codec"] == "unknown":
        if b"ANMF" in [c.encode("ascii") for c in info["chunks"]]:
            info["animated"] = True
    if info["width"] <= 0 or info["height"] <= 0:
        raise ValueError("WebP 无法解析图像尺寸（可能不是 VP8/VP8L/VP8X 格式）")
    if info["codec"] == "unknown" and any(c in info["chunks"] for c in ("ANMF", "ALPH")):
        info["codec"] = "VP8X"
    return info



def decode_webp_bytes(data: bytes) -> np.ndarray:
    """解码 WebP 首帧为 uint8 (H,W,3) 或带 alpha 的 (H,W,4)。

    像素路径：
    - 静态 VP8L（无损，含 alpha、Predictor/Color/SubtractGreen/ColorIndexing 变换）：
      走自研纯 NumPy/标准库 ``webp_lossless.decode_vp8l_payload``，不依赖 Pillow；
    - VP8 有损或带独立 ALPH 块的扩展格式：回退到可选 Pillow 后端；
    - 两者都不可用时明确报错，不伪造结果。``probe_webp_bytes`` 始终纯标准库。
    """
    introspect = probe_webp_bytes(data)
    chunks = _webp_chunks(data)
    vp8l = next((data[s:e] for fc, s, e in chunks if fc == b"VP8L"), None)
    alph = next((data[s:e] for fc, s, e in chunks if fc == b"ALPH"), None)
    vp8 = next((data[s:e] for fc, s, e in chunks if fc == b"VP8 "), None)
    if vp8l is not None and alph is None:
        from .webp_lossless import decode_vp8l_payload
        rgba = decode_vp8l_payload(vp8l)
        if introspect["has_alpha"]:
            return rgba
        return rgba[:, :, :3]
    # VP8 有损颜色像素需要 Pillow；独立 ALPH 的 alpha 平面由自研解码器负责，
    # 这样 alpha 滤波/压缩逻辑不再依赖 Pillow 的 alpha 处理。
    pure_alpha = None
    if alph is not None and vp8 is not None:
        from .webp_alpha import decode_webp_alpha
        pure_alpha = decode_webp_alpha(alph, introspect["width"], introspect["height"])
    try:
        _PILImage = _optional_module("PIL.Image")
    except Exception as exc:  # pragma: no cover - 由环境决定
        if pure_alpha is not None:
            raise ValueError(
                "该 WebP 的独立 ALPH alpha 已可由自研 decode_webp_alpha 解码，"
                "但有损 VP8 颜色像素仍需要可选的 Pillow 后端；"
                "当前环境仍可用 probe_webp_bytes / inspect_vp8_bytes 读取容器与帧头"
            ) from exc
        raise ValueError(
            "该 WebP 包含有损 VP8 块，需要可选的 Pillow 后端；"
            "自研纯 NumPy 解码路径目前覆盖 VP8L 无损静态图、全 VP8L 动画与 ALPH alpha 平面，"
            "当前环境仍可用 probe_webp_bytes 读取容器元数据"
        ) from exc
    import io
    try:
        with _PILImage.open(io.BytesIO(data)) as im:
            if getattr(im, "is_animated", False):
                im.seek(0)
            im.load()
            want_alpha = introspect["has_alpha"] or im.mode in ("RGBA", "LA", "PA")
            if pure_alpha is not None:
                rgb = np.array(im.convert("RGB"), dtype=np.uint8)
                if rgb.shape[:2] != pure_alpha.shape:
                    raise ValueError("ALPH 尺寸与 VP8 画布不一致")
                return np.dstack([rgb, pure_alpha])
            arr = np.array(im.convert("RGBA" if want_alpha else "RGB"), dtype=np.uint8)
            return arr
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"WebP 像素解码失败: {exc}") from exc


class _WebPPureUnsupported(Exception):
    """动画中含 VP8 有损帧或独立 ALPH 块，需要回退 Pillow。"""


def encode_webp_lossless_bytes(image) -> bytes:
    """纯自研 VP8L 编码：把图像无损编码为完整静态 WebP 字节串。"""
    from .webp_lossless import encode_webp_lossless_bytes as _encode
    return _encode(image)


def save_webp_lossless(path: str, image) -> str:
    """纯自研 VP8L 编码：把图像无损保存为 WebP 文件。"""
    from .webp_lossless import save_webp_lossless as _save
    return _save(path, image)


def encode_webp_animation_bytes(frames, durations=None, loop_count: int = 0,
                                background=(0, 0, 0, 0)) -> bytes:
    """纯自研 VP8L/RIFF 编码：把多帧图像无损编码为动画 WebP 字节串。"""
    from .webp_lossless import encode_webp_animation_bytes as _encode
    return _encode(frames, durations=durations, loop_count=loop_count,
                   background=background)


def save_webp_animation(path: str, frames, durations=None, loop_count: int = 0,
                        background=(0, 0, 0, 0)) -> str:
    """纯自研 VP8L/RIFF 编码：把多帧图像无损保存为动画 WebP 文件。"""
    from .webp_lossless import save_webp_animation as _save
    return _save(path, frames, durations=durations, loop_count=loop_count,
                 background=background)


def _blend_argb_over(src: int, dst: int) -> int:
    """按 RFC 9649 的 alpha 混合公式把非预乘 src 叠到 dst 上。"""
    sa = (src >> 24) & 0xFF
    if sa == 255:
        return src
    if sa == 0:
        return dst
    da = (dst >> 24) & 0xFF
    if da == 0:
        return src
    sw = da * (255 - sa) / 255.0
    out_a = sa + sw
    if out_a <= 0:
        return 0
    inv = 1.0 / out_a
    sr, sg, sb = (src >> 16) & 0xFF, (src >> 8) & 0xFF, src & 0xFF
    dr, dg, db = (dst >> 16) & 0xFF, (dst >> 8) & 0xFF, dst & 0xFF
    r = min(255, int((sr * sa + dr * sw) * inv + 0.5))
    g = min(255, int((sg * sa + dg * sw) * inv + 0.5))
    b = min(255, int((sb * sa + db * sw) * inv + 0.5))
    a = min(255, int(out_a + 0.5))
    return (a << 24) | (r << 16) | (g << 8) | b


def _argb_list_to_array(pixels: list, width: int, height: int,
                        want_alpha: bool) -> np.ndarray:
    channels = 4 if want_alpha else 3
    arr = np.empty((height, width, channels), dtype=np.uint8)
    for i, p in enumerate(pixels):
        y, x = divmod(i, width)
        arr[y, x, 0] = (p >> 16) & 0xFF
        arr[y, x, 1] = (p >> 8) & 0xFF
        arr[y, x, 2] = p & 0xFF
        if want_alpha:
            arr[y, x, 3] = (p >> 24) & 0xFF
    return arr


def _webp_parse_animation(data: bytes):
    """解析 VP8X 动画的 ANIM 与全部 ANMF 帧（含子 chunk），返回 (背景色, 循环数, 帧列表)。"""
    chunks = _webp_chunks(data)
    bg = 0x00000000
    loop_count = 0
    anmfs = []
    for fourcc, start, stop in chunks:
        payload = data[start:stop]
        if fourcc == b"ANIM" and len(payload) >= 6:
            b, g, r, a = payload[0], payload[1], payload[2], payload[3]
            bg = (a << 24) | (r << 16) | (g << 8) | b
            loop_count = int.from_bytes(payload[4:6], "little")
        elif fourcc == b"ANMF":
            anmfs.append(payload)
    if not anmfs:
        raise _WebPPureUnsupported("没有 ANMF 帧")
    parsed = []
    for frame in anmfs:
        if len(frame) < 16:
            raise ValueError("WebP ANMF chunk 过短")
        fx = int.from_bytes(frame[0:3], "little") * 2
        fy = int.from_bytes(frame[3:6], "little") * 2
        fw = int.from_bytes(frame[6:9], "little") + 1
        fh = int.from_bytes(frame[9:12], "little") + 1
        duration = int.from_bytes(frame[12:15], "little")
        flags = frame[15]
        dispose = flags & 0x1
        no_blend = (flags >> 1) & 0x1
        pos = 16
        alph = None
        vp8 = None
        vp8l = None
        while pos + 8 <= len(frame):
            fourcc = frame[pos:pos + 4]
            size = struct.unpack("<I", frame[pos + 4:pos + 8])[0]
            s, e = pos + 8, pos + 8 + size
            if e > len(frame):
                raise ValueError("WebP ANMF 子 chunk 长度越界")
            payload = frame[s:e]
            if fourcc == b"ALPH":
                if alph is not None:
                    raise ValueError("WebP ANMF 包含多个 ALPH 子 chunk")
                alph = payload
            elif fourcc in (b"VP8 ", b"VP8L"):
                if vp8 is not None or vp8l is not None:
                    raise ValueError("WebP ANMF 包含多个位流子 chunk")
                if fourcc == b"VP8 ":
                    vp8 = payload
                else:
                    vp8l = payload
            pos = e + (size & 1)
        if vp8 is None and vp8l is None:
            raise ValueError("WebP ANMF 缺少位流子 chunk")
        parsed.append({
            "fx": fx, "fy": fy, "fw": fw, "fh": fh,
            "duration": duration, "dispose": dispose, "no_blend": no_blend,
            "alph": alph, "vp8": vp8, "vp8l": vp8l,
        })
    return bg, loop_count, parsed


def _composite_webp_animation(canvas_w: int, canvas_h: int, bg: int, parsed: list,
                              decode_frame, want_alpha: bool,
                              backend_label: str, introspect: dict, loop_count: int):
    """按 RFC 9649 动画渲染伪代码合成帧；decode_frame(frame) 返回 (ARGB 像素列表, w, h)。"""
    canvas = [bg] * (canvas_w * canvas_h)
    frames = []
    durations = []
    prev_dispose = 0
    prev_rect = None
    for fr in parsed:
        fx, fy, fw, fh = fr["fx"], fr["fy"], fr["fw"], fr["fh"]
        dispose, no_blend, duration = fr["dispose"], fr["no_blend"], fr["duration"]
        if prev_dispose == 1 and prev_rect is not None:
            rx, ry, rw, rh = prev_rect
            for y in range(ry, ry + rh):
                row = y * canvas_w
                for x in range(rx, rx + rw):
                    canvas[row + x] = bg
        if fx < 0 or fy < 0 or fx + fw > canvas_w or fy + fh > canvas_h:
            raise ValueError("WebP ANMF 帧矩形超出画布")
        src_pixels, sw, sh = decode_frame(fr)
        if sw != fw or sh != fh:
            raise ValueError(f"WebP ANMF 帧尺寸不一致: 声明 {fw}x{fh}，位流为 {sw}x{sh}")
        if no_blend:
            for y in range(fh):
                dst_row = (fy + y) * canvas_w + fx
                src_row = y * fw
                for x in range(fw):
                    canvas[dst_row + x] = src_pixels[src_row + x]
        else:
            for y in range(fh):
                dst_row = (fy + y) * canvas_w + fx
                src_row = y * fw
                for x in range(fw):
                    canvas[dst_row + x] = _blend_argb_over(
                        src_pixels[src_row + x], canvas[dst_row + x])
        frames.append(_argb_list_to_array(canvas, canvas_w, canvas_h, want_alpha))
        durations.append(duration)
        prev_dispose = dispose
        prev_rect = (fx, fy, fw, fh) if dispose else None
    introspect["pixel_backend"] = backend_label
    introspect["durations"] = durations
    introspect["loop_count"] = loop_count
    return frames


def _decode_webp_vp8l_animation(data: bytes, introspect: dict):
    """纯 NumPy 合成全 VP8L 帧的 ANMF 动画；遇到 VP8/ALPH 抛 _WebPPureUnsupported。"""
    from .webp_lossless import decode_vp8l_to_argb

    canvas_w, canvas_h = int(introspect["width"]), int(introspect["height"])
    bg, loop_count, parsed = _webp_parse_animation(data)
    for fr in parsed:
        if fr["alph"] is not None:
            raise _WebPPureUnsupported("ANMF 含独立 ALPH 块")
        if fr["vp8"] is not None:
            raise _WebPPureUnsupported("ANMF 含 VP8 有损帧")

    def decode_frame(fr):
        return decode_vp8l_to_argb(fr["vp8l"])

    want_alpha = bool(introspect["has_alpha"])
    return _composite_webp_animation(
        canvas_w, canvas_h, bg, parsed, decode_frame, want_alpha,
        "numpy_vp8l_animation", introspect, loop_count)


def _wrap_vp8_as_webp(payload: bytes) -> bytes:
    """把单个 VP8 chunk payload 包成最小 RIFF/WEBP，仅供可选 Pillow 解码颜色像素。"""
    pad = b"\x00" if len(payload) & 1 else b""
    body = b"WEBP" + b"VP8 " + struct.pack("<I", len(payload)) + payload + pad
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _decode_webp_mixed_animation(data: bytes, introspect: dict):
    """混合动画：VP8 颜色像素用可选 Pillow，ALPH/VP8L/混合/合成全部自研。

    纯 VP8L 动画应优先走 ``_decode_webp_vp8l_animation``；本函数用于含 VP8
    或独立 ALPH 的动画，未安装 Pillow 且存在 VP8 颜色帧时明确报错。
    """
    from .webp_lossless import decode_vp8l_to_argb
    from .webp_alpha import decode_webp_alpha

    canvas_w, canvas_h = int(introspect["width"]), int(introspect["height"])
    bg, loop_count, parsed = _webp_parse_animation(data)
    need_vp8 = any(fr["vp8"] is not None for fr in parsed)
    pil = None
    if need_vp8:
        try:
            _PILImage = _optional_module("PIL.Image")
            pil = _PILImage
        except Exception as exc:  # pragma: no cover - 由环境决定
            raise ValueError(
                "该 WebP 动画含 VP8 有损帧，颜色像素需要可选的 Pillow 后端；"
                "独立 ALPH alpha 平面与画布合成已由自研 NumPy 解码器完成。"
                "若只需 alpha，可用 decode_webp_alpha 单独解码 ALPH chunk"
            ) from exc
    import io

    def decode_frame(fr):
        fw, fh = fr["fw"], fr["fh"]
        if fr["vp8l"] is not None:
            if fr["alph"] is not None:
                raise ValueError("WebP VP8L 帧不应包含独立 ALPH 子 chunk")
            return decode_vp8l_to_argb(fr["vp8l"])
        try:
            with pil.open(io.BytesIO(_wrap_vp8_as_webp(fr["vp8"]))) as im:
                im.load()
                rgb = np.array(im.convert("RGB"), dtype=np.uint8)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"WebP VP8 帧颜色解码失败: {exc}") from exc
        if rgb.shape[:2] != (fh, fw):
            raise ValueError(f"WebP ANMF VP8 帧尺寸不一致: 声明 {fw}x{fh}，位流为 {rgb.shape[1]}x{rgb.shape[0]}")
        if fr["alph"] is not None:
            alpha = decode_webp_alpha(fr["alph"], fw, fh)
        else:
            alpha = np.full((fh, fw), 255, dtype=np.uint8)
        pixels = [0] * (fw * fh)
        for y in range(fh):
            row = y * fw
            for x in range(fw):
                a = int(alpha[y, x])
                r = int(rgb[y, x, 0])
                g = int(rgb[y, x, 1])
                b = int(rgb[y, x, 2])
                pixels[row + x] = (a << 24) | (r << 16) | (g << 8) | b
        return pixels, fw, fh

    want_alpha = bool(introspect["has_alpha"])
    label = "numpy_alph+pillow_vp8_animation" if need_vp8 else "numpy_alph_animation"
    return _composite_webp_animation(
        canvas_w, canvas_h, bg, parsed, decode_frame, want_alpha,
        label, introspect, loop_count)


def decode_webp_frames(data: bytes) -> Tuple[list, dict]:
    """解码 WebP（静态 1 帧或动画多帧）为 (frames, info)。

    全 VP8L 的无损静态图与动画走纯 NumPy 自研路径；含 VP8 有损帧或独立 ALPH
    块的静态图/动画由自研 ALPH 解码与画布合成处理，仅 VP8 颜色像素回退到可选
    Pillow，未安装且确实需要 VP8 颜色时给出明确错误。
    """
    introspect = probe_webp_bytes(data)
    if introspect["animated"]:
        try:
            frames = _decode_webp_vp8l_animation(data, introspect)
            introspect["frame_count"] = len(frames)
            return frames, introspect
        except _WebPPureUnsupported:
            pass
        try:
            frames = _decode_webp_mixed_animation(data, introspect)
            introspect["frame_count"] = len(frames)
            return frames, introspect
        except _WebPPureUnsupported:
            pass
    else:
        chunks = _webp_chunks(data)
        vp8l = next((data[s:e] for fc, s, e in chunks if fc == b"VP8L"), None)
        has_alph = any(fc == b"ALPH" for fc, _, _ in chunks)
        if vp8l is not None and not has_alph:
            frames = [decode_webp_bytes(data)]
            introspect["pixel_backend"] = "numpy_vp8l"
            introspect["frame_count"] = 1
            return frames, introspect
        if has_alph:
            has_vp8 = any(fc == b"VP8 " for fc, _, _ in chunks)
            frames = [decode_webp_bytes(data)]
            introspect["pixel_backend"] = (
                "numpy_alph+pillow_vp8" if has_vp8 else "pillow")
            introspect["frame_count"] = 1
            return frames, introspect
    try:
        _PILImage = _optional_module("PIL.Image")
    except Exception as exc:
        raise ValueError(
            "WebP 动画包含 VP8 有损帧或独立 ALPH 块，需要可选的 Pillow 后端"
        ) from exc
    import io
    frames = []
    try:
        with _PILImage.open(io.BytesIO(data)) as im:
            n = getattr(im, "n_frames", 1)
            for i in range(n):
                if n > 1:
                    im.seek(i)
                im.load()
                want_alpha = introspect["has_alpha"] or im.mode in ("RGBA", "LA", "PA")
                frames.append(np.array(im.convert("RGBA" if want_alpha else "RGB"), dtype=np.uint8))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"WebP 帧解码失败: {exc}") from exc
    introspect["pixel_backend"] = "pillow"
    introspect["frame_count"] = len(frames)
    return frames, introspect


def _gif_subblocks(data: bytes, pos: int):
    chunks = []
    while pos < len(data):
        n = data[pos]
        pos += 1
        if n == 0:
            break
        chunks.append(data[pos:pos + n])
        pos += n
    return b"".join(chunks), pos


def _gif_lzw_decode(payload: bytes, min_code_size: int, expected: int) -> bytes:
    clear = 1 << min_code_size
    end = clear + 1
    code_size = min_code_size + 1
    table = [bytes([i]) for i in range(clear)] + [None, None]
    next_code = end + 1
    out = bytearray()
    bitpos = 0
    total_bits = len(payload) * 8
    prev = None
    while bitpos + code_size <= total_bits and len(out) < expected:
        byte_i = bitpos >> 3
        shift = bitpos & 7
        val = int.from_bytes(payload[byte_i:byte_i + 3], "little") >> shift
        code = val & ((1 << code_size) - 1)
        bitpos += code_size
        if code == clear:
            table = [bytes([i]) for i in range(clear)] + [None, None]
            code_size = min_code_size + 1
            next_code = end + 1
            prev = None
            continue
        if code == end:
            break
        if code < len(table) and table[code] is not None:
            entry = table[code]
        elif code == next_code and prev is not None:
            entry = prev + prev[:1]
        else:
            break
        out.extend(entry)
        if prev is not None:
            if next_code < 4096:
                new = prev + entry[:1]
                if next_code < len(table):
                    table[next_code] = new
                else:
                    table.append(new)
                next_code += 1
                if next_code == (1 << code_size) and code_size < 12:
                    code_size += 1
        prev = entry
    return bytes(out[:expected])


def decode_gif_frames(data: bytes) -> Tuple[list, dict]:
    """解码 GIF87a/89a（含 LZW、局部色表、透明、隔行、多帧合成）。

    返回 (rgba_frames, info)，frame 为 uint8 (H,W,4)，info 含 size/loop/delays_ms。
    """
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("不是 GIF 文件")
    width, height = struct.unpack("<HH", data[6:10])
    packed = data[10]
    pos = 13
    gct = None
    if packed & 0x80:
        size = 2 ** ((packed & 7) + 1)
        gct = np.frombuffer(data, dtype=np.uint8, count=size * 3, offset=pos).reshape(size, 3)
        pos += size * 3
    canvas = np.zeros((height, width, 4), dtype=np.uint8)
    frames, delays = [], []
    loop = 0
    delay_ms, disposal, trans_idx = 0, 0, None
    while pos < len(data):
        b = data[pos]
        pos += 1
        if b == 0x3B:
            break
        if b == 0x21:
            label = data[pos]
            pos += 1
            if label == 0xF9:
                bsize = data[pos]
                pos += 1
                block = data[pos:pos + bsize]
                pos += bsize + 1  # 跳过分块结束符
                gpacked = block[0]
                disposal = (gpacked >> 2) & 7
                trans_idx = block[3] if (gpacked & 1) else None
                delay_ms = int.from_bytes(block[1:3], "little") * 10
            elif label == 0xFF:
                bsize = data[pos]
                pos += 1
                appid = data[pos:pos + bsize]
                pos += bsize
                sub, pos = _gif_subblocks(data, pos)
                if appid.startswith(b"NETSCAPE") and len(sub) >= 3 and sub[0] == 1:
                    loop = sub[1] | (sub[2] << 8)
            else:
                if label == 0x01:  # Plain Text 固定块头
                    bsize = data[pos]
                    pos += 1 + bsize
                _, pos = _gif_subblocks(data, pos)
        elif b == 0x2C:
            left, top, fw, fh = struct.unpack("<HHHH", data[pos:pos + 8])
            pos += 8
            ipacked = data[pos]
            pos += 1
            palette = gct
            if ipacked & 0x80:
                size = 2 ** ((ipacked & 7) + 1)
                palette = np.frombuffer(data, dtype=np.uint8, count=size * 3, offset=pos).reshape(size, 3)
                pos += size * 3
            if palette is None:
                raise ValueError("GIF 缺少调色板")
            min_code = data[pos]
            pos += 1
            payload, pos = _gif_subblocks(data, pos)
            idx = np.frombuffer(_gif_lzw_decode(payload, min_code, fw * fh),
                                dtype=np.uint8).reshape(fh, fw)
            if ipacked & 0x40:  # 隔行
                rows = np.empty_like(idx)
                r = 0
                for start, step in ((0, 8), (4, 8), (2, 4), (1, 2)):
                    for y in range(start, fh, step):
                        rows[y] = idx[r]
                        r += 1
                idx = rows
            rgba = np.zeros((fh, fw, 4), dtype=np.uint8)
            rgba[:, :, :3] = palette[idx]
            rgba[:, :, 3] = 255
            if trans_idx is not None:
                rgba[:, :, 3] = np.where(idx == trans_idx, 0, 255)
            prev_canvas = canvas.copy() if disposal == 3 else None
            region = canvas[top:top + fh, left:left + fw]
            if trans_idx is None:
                region[...] = rgba
            else:
                mask = rgba[:, :, 3] > 0
                region[mask] = rgba[mask]
            frames.append(canvas.copy())
            delays.append(delay_ms)
            if disposal == 2:
                canvas[top:top + fh, left:left + fw] = 0
            elif disposal == 3 and prev_canvas is not None:
                canvas = prev_canvas
            delay_ms, disposal, trans_idx = 0, 0, None
        else:
            break
    if not frames:
        raise ValueError("GIF 不包含图像帧")
    info = {"size": (height, width), "loop": loop, "delays_ms": delays}
    return frames, info


def decode_gif_bytes(data: bytes) -> list:
    """解码 GIF 为 RGBA uint8 帧列表。"""
    return decode_gif_frames(data)[0]


def load_gif(path: str) -> list:
    """读取 GIF 文件为 RGBA uint8 帧列表。"""
    with open(path, "rb") as f:
        return decode_gif_bytes(f.read())


class _BitWriter:
    def __init__(self) -> None:
        self.out = bytearray()
        self.buf = 0
        self.cnt = 0

    def write(self, code: int, size: int) -> None:
        self.buf |= int(code) << self.cnt
        self.cnt += size
        while self.cnt >= 8:
            self.out.append(self.buf & 0xFF)
            self.buf >>= 8
            self.cnt -= 8

    def finish(self) -> bytes:
        if self.cnt > 0:
            self.out.append(self.buf & 0xFF)
        return bytes(self.out)


def _gif_lzw_encode(indices: np.ndarray, min_code_size: int = 8) -> bytes:
    flat = np.asarray(indices, dtype=np.uint8).reshape(-1)
    clear = 1 << min_code_size
    end = clear + 1
    writer = _BitWriter()
    code_size = min_code_size + 1
    next_code = end + 1
    table = {}
    writer.write(clear, code_size)
    if flat.size == 0:
        writer.write(end, code_size)
        return writer.finish()
    prefix = int(flat[0])
    for byte in flat[1:]:
        k = int(byte)
        key = (prefix, k)
        code = table.get(key)
        if code is not None:
            prefix = code
            continue
        writer.write(prefix, code_size)
        if next_code < 4096:
            table[key] = next_code
            next_code += 1
            # 解码器表项比编码器滞后一项，因此编码器在 next_code 越过阈值后才增位宽
            if next_code > (1 << code_size) and code_size < 12:
                code_size += 1
        else:
            writer.write(clear, code_size)
            table.clear()
            code_size = min_code_size + 1
            next_code = end + 1
        prefix = k
    writer.write(prefix, code_size)
    writer.write(end, code_size)
    return writer.finish()


def _gif_pack_subblocks(payload: bytes) -> bytes:
    out = bytearray()
    for i in range(0, len(payload), 255):
        chunk = payload[i:i + 255]
        out.append(len(chunk))
        out.extend(chunk)
    out.append(0)
    return bytes(out)


def _gif_332_palette() -> np.ndarray:
    pal = np.zeros((256, 3), dtype=np.uint8)
    for i in range(256):
        r = (i >> 5) & 7
        g = (i >> 2) & 7
        b = i & 3
        pal[i] = (int(round(r * 255 / 7.0)), int(round(g * 255 / 7.0)), int(round(b * 255 / 3.0)))
    return pal


def _gif_quantize_332(frame: np.ndarray) -> np.ndarray:
    arr = np.asarray(frame)
    if arr.dtype != np.uint8:
        arr = np.clip(arr.astype(np.float64) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        arr = np.repeat(arr[:, :, None], 3, axis=2)
    elif arr.shape[2] == 4:
        arr = arr[:, :, :3]
    r = arr[:, :, 0].astype(np.uint16)
    g = arr[:, :, 1].astype(np.uint16)
    b = arr[:, :, 2].astype(np.uint16)
    return (((r >> 5) << 5) | ((g >> 5) << 2) | (b >> 6)).astype(np.uint8)


def save_gif(path: str, frames, fps: float = 4.0, loop: int = 0) -> str:
    """把多帧图像保存为 GIF89a（3-3-2 固定调色板，无外部依赖）。

    frames 支持 (F,H,W) / (F,H,W,3) / (F,H,W,4) 数组或帧列表，值域 uint8 [0,255] 或 float [0,1]。
    """
    if isinstance(frames, np.ndarray) and frames.ndim == 4:
        frame_list = [frames[i] for i in range(frames.shape[0])]
    elif isinstance(frames, np.ndarray) and frames.ndim == 3 and frames.shape[2] in (3, 4):
        frame_list = [frames]
    else:
        frame_list = list(frames)
    if not frame_list:
        raise ValueError("save_gif 需要至少一帧")
    first = np.asarray(frame_list[0])
    if first.ndim == 2:
        fh, fw = first.shape
    else:
        fh, fw = first.shape[0], first.shape[1]
    delay_cs = int(round(100.0 / max(float(fps), 0.1)))
    pal = _gif_332_palette()
    out = bytearray(b"GIF89a")
    out.extend(struct.pack("<HHBBB", fw, fh, 0xF7, 0, 0))
    out.extend(pal.tobytes())
    if len(frame_list) > 1:
        out.extend(b"\x21\xFF\x0BNETSCAPE2.0\x03\x01" + struct.pack("<H", int(loop)) + b"\x00")
    for fi, frame in enumerate(frame_list):
        arr = np.asarray(frame)
        if arr.ndim == 3 and arr.shape[2] not in (3, 4):
            arr = arr[:, :, 0]
        if arr.shape[0] != fh or arr.shape[1] != fw:
            raise ValueError(f"第 {fi} 帧尺寸不一致: {arr.shape[:2]} vs {(fh, fw)}")
        if len(frame_list) > 1 or delay_cs > 0:
            out.extend(b"\x21\xF9\x04\x00" + struct.pack("<H", delay_cs) + b"\x00\x00")
        out.extend(b"\x2C" + struct.pack("<HHHH", 0, 0, fw, fh) + b"\x00")
        idx = _gif_quantize_332(arr)
        out.append(8)
        out.extend(_gif_pack_subblocks(_gif_lzw_encode(idx, 8)))
    out.append(0x3B)
    with open(path, "wb") as f:
        f.write(bytes(out))
    return str(path)


def resize_image(image: np.ndarray, size: Tuple[int, int]) -> np.ndarray:
    """双线性缩放图像到 (H,W)；channels-last。"""
    arr = np.asarray(image, dtype=np.float64)
    squeeze = arr.ndim == 2
    if squeeze:
        arr = arr[:, :, None]
    old_h, old_w, c = arr.shape
    new_h, new_w = int(size[0]), int(size[1])
    if old_h == new_h and old_w == new_w:
        return arr[:, :, 0] if squeeze else arr
    ys = (np.arange(new_h) + 0.5) * old_h / new_h - 0.5
    xs = (np.arange(new_w) + 0.5) * old_w / new_w - 0.5
    ys = np.clip(ys, 0, old_h - 1)
    xs = np.clip(xs, 0, old_w - 1)
    y0 = np.floor(ys).astype(int)
    x0 = np.floor(xs).astype(int)
    y1 = np.minimum(y0 + 1, old_h - 1)
    x1 = np.minimum(x0 + 1, old_w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    top = arr[y0][:, x0] * (1 - wx) + arr[y0][:, x1] * wx
    bottom = arr[y1][:, x0] * (1 - wx) + arr[y1][:, x1] * wx
    out = top * (1 - wy) + bottom * wy
    return out[:, :, 0] if squeeze else out


def load_image(path: str, size: Optional[Tuple[int, int]] = None, channels: int = 3,
               normalize: bool = True, value_range: str = "01") -> np.ndarray:
    """读取 PNG/BMP/PNM/GIF（首帧）/JPEG（基线+渐进式）/WebP 为 float64 (H,W,channels) 特征图。

    WebP 的 VP8L 无损像素由自研纯 NumPy 路径解码；VP8 有损与独立 ALPH 块回退可选 Pillow，
    未安装 Pillow 时对 VP8/ALPH 明确报错，仍可用 ``probe_webp_bytes`` 读取容器元数据。
    value_range: ``"01"`` -> [0,1]；``"11"`` -> [-1,1]。
    """
    with open(path, "rb") as f:
        data = f.read()
    low = path.lower()
    if data.startswith(_PNG_SIG) or low.endswith(".png"):
        arr = decode_png_bytes(data)
    elif data[:2] == b"BM" or low.endswith(".bmp"):
        arr = decode_bmp_bytes(data)
    elif data[:6] in (b"GIF87a", b"GIF89a") or low.endswith(".gif"):
        arr = decode_gif_bytes(data)[0][:, :, :3]
    elif data[:2] == b"\xff\xd8" or low.endswith((".jpg", ".jpeg")):
        arr = decode_jpeg_bytes(data)
    elif (data[:4] == b"RIFF" and data[8:12] == b"WEBP") or low.endswith(".webp"):
        arr = decode_webp_bytes(data)
    else:
        arr = decode_pnm_bytes(data)
    img = arr.astype(np.float64) / 255.0
    if img.ndim == 2:
        img = img[:, :, None]
    if img.shape[2] == 2:  # gray + alpha
        img = img[:, :, :1]
    if channels == 1 and img.shape[2] >= 3:
        img = (0.299 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 2])[:, :, None]
    elif channels == 3 and img.shape[2] == 1:
        img = np.repeat(img, 3, axis=2)
    elif channels == 3 and img.shape[2] > 3:
        img = img[:, :, :3]
    if size is not None:
        img = resize_image(img, size)
    if not normalize:
        return img * 255.0
    if value_range == "11":
        return img * 2.0 - 1.0
    if value_range != "01":
        raise ValueError("value_range 仅支持 '01' 或 '11'")
    return img


# --------------------------------------------------------------------------- #
# 音频 WAV 与 mel 特征
# --------------------------------------------------------------------------- #
def decode_wav_bytes(data: bytes) -> Tuple[np.ndarray, int]:
    """用标准库 wave 解码 PCM WAV，返回 (单声道 float64 波形, 采样率)。"""
    import io
    with wave.open(io.BytesIO(data), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sampwidth == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sampwidth == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sampwidth == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        val = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        val = np.where(val >= 0x800000, val - 0x1000000, val)
        x = val.astype(np.float64) / 8388608.0
    elif sampwidth == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 采样位宽: {sampwidth * 8} bit")
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    return x, int(sr)


def resample_audio(samples: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    """线性插值重采样（纯 NumPy，无外部依赖）。"""
    x = np.asarray(samples, dtype=np.float64)
    if sr == target_sr or x.size == 0:
        return x
    new_len = max(1, int(round(x.size * target_sr / float(sr))))
    old_pos = np.arange(new_len, dtype=np.float64) * (sr / float(target_sr))
    old_pos = np.clip(old_pos, 0, x.size - 1)
    return np.interp(old_pos, np.arange(x.size, dtype=np.float64), x)


def mel_filterbank(sr: int, n_fft: int, n_mels: int, fmin: float = 0.0,
                   fmax: Optional[float] = None) -> np.ndarray:
    """HTK 风格三角 mel 滤波器组，形状 (n_mels, n_fft//2+1)。"""
    fmax = sr / 2.0 if fmax is None else float(fmax)
    n_freqs = n_fft // 2 + 1
    hz = np.linspace(0.0, sr / 2.0, n_freqs)

    def hz_to_mel(f):
        return 2595.0 * np.log10(1.0 + np.asarray(f) / 700.0)

    def mel_to_hz(m):
        return 700.0 * (10.0 ** (np.asarray(m) / 2595.0) - 1.0)

    mels = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
    hz_pts = mel_to_hz(mels)
    fb = np.zeros((n_mels, n_freqs), dtype=np.float64)
    for m in range(n_mels):
        left, center, right = hz_pts[m], hz_pts[m + 1], hz_pts[m + 2]
        up = (hz - left) / max(center - left, 1e-9)
        down = (right - hz) / max(right - center, 1e-9)
        fb[m] = np.maximum(0.0, np.minimum(up, down))
    return fb


def log_mel_spectrogram(samples: np.ndarray, sr: int = 16000, n_mels: int = 64,
                        n_fft: int = 400, hop_length: int = 160,
                        fmin: float = 0.0, fmax: Optional[float] = None) -> np.ndarray:
    """纯 NumPy 对数 mel 谱：返回 (帧数, n_mels)，可直接作为 AudioEncoder 输入。"""
    x = np.asarray(samples, dtype=np.float64).reshape(-1)
    if x.size == 0:
        x = np.zeros(n_fft, dtype=np.float64)
    if x.size < n_fft:
        x = np.pad(x, (0, n_fft - x.size))
    x = np.pad(x, (n_fft // 2, n_fft // 2), mode="reflect")
    n_frames = 1 + (x.size - n_fft) // hop_length
    frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop_length][:n_frames]
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n_fft) / max(1, n_fft - 1))
    spec = np.fft.rfft(frames * window[None, :], axis=-1)
    power = (spec.real ** 2 + spec.imag ** 2)
    fb = mel_filterbank(sr, n_fft, n_mels, fmin=fmin, fmax=fmax)
    mel = power @ fb.T
    return np.log(mel + 1e-6)


def save_wav(path: str, samples: np.ndarray, sr: int = 16000) -> str:
    """把单声道 float 波形（[-1,1]）保存为 16-bit PCM WAV。"""
    x = np.asarray(samples, dtype=np.float64).reshape(-1)
    x = np.clip(x, -1.0, 1.0)
    pcm = np.round(x * 32767.0).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm.tobytes())
    return str(path)


def _irfft_frames_to_wave(spec: np.ndarray, window: np.ndarray, n_fft: int,
                          hop_length: int) -> np.ndarray:
    n_frames = spec.shape[0]
    frames = np.fft.irfft(spec, n=n_fft, axis=-1) * window[None, :]
    y = np.zeros(n_fft + (n_frames - 1) * hop_length, dtype=np.float64)
    norm = np.zeros_like(y)
    w2 = window ** 2
    for i in range(n_frames):
        s = i * hop_length
        y[s:s + n_fft] += frames[i]
        norm[s:s + n_fft] += w2
    return y / np.maximum(norm, 1e-8)


def mel_to_waveform(log_mel: np.ndarray, sr: int = 16000, n_fft: int = 400,
                    hop_length: int = 160, n_mels: Optional[int] = None,
                    fmin: float = 0.0, fmax: Optional[float] = None,
                    n_iter: int = 8, rng: Optional[np.random.Generator] = None) -> np.ndarray:
    """纯 NumPy 的 log-mel 近似反演：mel 伪逆 + Griffin-Lim 相位重建，返回单声道波形。"""
    lm = np.asarray(log_mel, dtype=np.float64)
    if lm.ndim == 1:
        lm = lm[None, :]
    if lm.ndim != 2:
        raise ValueError("log_mel 形状应为 (T,n_mels)")
    n_frames, m = lm.shape
    n_mels = int(n_mels or m)
    fb = mel_filterbank(sr, n_fft, n_mels, fmin=fmin, fmax=fmax)
    pinv = np.linalg.pinv(fb)  # (n_freqs, n_mels)
    mel_power = np.maximum(np.exp(np.clip(lm, -20.0, 20.0)) - 1e-6, 0.0)
    power = mel_power @ pinv.T
    power = np.maximum(power, 0.0)
    mag = np.sqrt(power)
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n_fft) / max(1, n_fft - 1))
    rng = rng or np.random.default_rng(0)
    phase = rng.uniform(-np.pi, np.pi, size=mag.shape)
    y = np.zeros(0, dtype=np.float64)
    for _ in range(max(1, int(n_iter))):
        spec = mag * np.exp(1j * phase)
        y = _irfft_frames_to_wave(spec, window, n_fft, hop_length)
        if y.size < n_fft:
            y = np.pad(y, (0, n_fft - y.size))
        frames = np.lib.stride_tricks.sliding_window_view(y, n_fft)[::hop_length][:n_frames]
        if frames.shape[0] < n_frames:
            pad = np.zeros((n_frames - frames.shape[0], n_fft), dtype=np.float64)
            frames = np.concatenate([frames, pad], axis=0)
        rec = np.fft.rfft(frames * window[None, :], axis=-1)
        phase = np.angle(rec)
    spec = mag * np.exp(1j * phase)
    y = _irfft_frames_to_wave(spec, window, n_fft, hop_length)
    start = n_fft // 2
    length = max(1, (n_frames - 1) * hop_length)
    out = y[start:start + length]
    if out.size < length:
        out = np.pad(out, (0, length - out.size))
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.98:
        out = out / peak * 0.98
    return out.astype(np.float64)


def load_audio(path: str, target_sr: int = 16000, n_mels: int = 64,
               n_fft: int = 400, hop_length: int = 160) -> Tuple[np.ndarray, int]:
    """读取 WAV 并返回 (log-mel (T,n_mels), target_sr)。"""
    with open(path, "rb") as f:
        data = f.read()
    samples, sr = decode_wav_bytes(data)
    samples = resample_audio(samples, sr, target_sr)
    feats = log_mel_spectrogram(samples, sr=target_sr, n_mels=n_mels,
                                n_fft=n_fft, hop_length=hop_length)
    return feats, int(target_sr)


__all__ = [
    "decode_png_bytes", "decode_bmp_bytes", "decode_pnm_bytes", "decode_jpeg_bytes",
    "load_image", "save_png",
    "decode_gif_bytes", "decode_gif_frames", "load_gif", "save_gif",
    "resize_image", "decode_wav_bytes", "resample_audio", "mel_filterbank",
    "log_mel_spectrogram", "mel_to_waveform", "save_wav", "load_audio",
]
