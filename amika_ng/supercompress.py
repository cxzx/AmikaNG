"""0.28.0：自研超级压缩（Amika-SC1 / AMSC1）——低配设备节省空间，全部能力按需解压可用。

算法（纯 Python 标准库原创实现，不依赖 zlib/lzma/zstd）：
  * 分块容器 AMSC1：魔数 + 原始大小 + SHA-256 + 分块大小 + 逐块（原长/压缩长/编码/载荷）；
  * 核心编码：64KB 窗口 LZSS + 位级打包（4 字节最小匹配、最长 65535、惰性哈希表、长匹配扩展）；
  * 块内自动择优：自研 LZSS 或原样存储（不可压时自动 store，保证不膨胀）；
  * 校验与安全解压：SHA-256 完整性校验、长度上限保护、损坏容器直接报错；
  * 工具：compress_bytes/decompress_bytes、compress_file/decompress_file、inspect、
    compress_directory/compact_directory（已校验解压成功后再删除原文件，可 dry-run）。

诚实边界：AMSC1 是面向低配设备空间节省的轻量自研编解码器，压缩率/速度通常不如 zstd/lzma
等成熟工业编解码器；它不会提升模型能力，只是把缓存/产物/冷数据无损压小，并在需要时解压。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path
from typing import Iterable, Optional

MAGIC = b"AMSC1"
VERSION = 1
HEADER_STRUCT = struct.Struct(">5sBQ32sI")   # magic, version, orig_size, sha256, chunk_size
CHUNK_HDR = struct.Struct(">BII")            # codec(0 store/1 lzss), orig_len, payload_len
DEFAULT_CHUNK = 256 * 1024
WINDOW = 65535
MIN_MATCH = 4
MAX_CHAIN = 16
CODEC_STORE = 0
CODEC_LZSS = 1
COMPRESS_VERSION = "0.28.0-amsc1"


class SuperCompressError(Exception):
    pass


class _BitWriter:
    def __init__(self):
        self.out = bytearray()
        self.buf = 0
        self.nbits = 0

    def write(self, value: int, bits: int) -> None:
        self.buf = (self.buf << bits) | (value & ((1 << bits) - 1))
        self.nbits += bits
        while self.nbits >= 8:
            self.nbits -= 8
            self.out.append((self.buf >> self.nbits) & 0xFF)
            self.buf &= (1 << self.nbits) - 1 if self.nbits else 0

    def finish(self) -> bytes:
        if self.nbits > 0:
            self.out.append((self.buf << (8 - self.nbits)) & 0xFF)
            self.buf = 0
            self.nbits = 0
        return bytes(self.out)


class _BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.byte_pos = 0
        self.buf = 0
        self.nbits = 0

    def read(self, bits: int) -> int:
        while self.nbits < bits:
            if self.byte_pos >= len(self.data):
                raise SuperCompressError("压缩流意外结束")
            self.buf = (self.buf << 8) | self.data[self.byte_pos]
            self.byte_pos += 1
            self.nbits += 8
        self.nbits -= bits
        val = (self.buf >> self.nbits) & ((1 << bits) - 1)
        self.buf &= (1 << self.nbits) - 1 if self.nbits else 0
        return val


def _hash4(data: bytes, i: int) -> int:
    # 自研 4 字节混合哈希（乘加 + 移位），映射到 16 位桶
    v = (data[i] * 2654435761) ^ (data[i + 1] * 2246822519) ^ \
        (data[i + 2] * 3266489917) ^ (data[i + 3] * 668265263)
    return ((v ^ (v >> 15)) * 2246822519 >> 12) & 0xFFFF


def lzss_compress(data: bytes) -> bytes:
    """自研 64KB 窗口 LZSS：flag 1 bit；字面量 8 bit；匹配 = 16 bit 距离 + 5 bit 长度。"""
    n = len(data)
    if n < MIN_MATCH:
        return data
    bw = _BitWriter()
    # 每桶记录最近若干位置，最多 MAX_CHAIN 个候选（提高压缩率，低配也可控）
    heads: dict[int, list[int]] = {}
    i = 0
    while i < n:
        best_len = 0
        best_dist = 0
        if i + MIN_MATCH <= n:
            h = _hash4(data, i)
            cands = heads.get(h)
            if cands:
                for prev in reversed(cands):
                    dist = i - prev
                    if dist <= 0 or dist > WINDOW:
                        continue
                    if data[prev:prev + MIN_MATCH] != data[i:i + MIN_MATCH]:
                        continue
                    max_l = min(65535, n - i)
                    ln = MIN_MATCH
                    # 快速比较：先按 16 字节块推进
                    while ln + 16 <= max_l and data[prev + ln:prev + ln + 16] == data[i + ln:i + ln + 16]:
                        ln += 16
                    while ln < max_l and data[prev + ln] == data[i + ln]:
                        ln += 1
                    if ln > best_len:
                        best_len = ln
                        best_dist = dist
                        if ln >= 258:
                            break
            # 更新哈希链
            cands = heads.get(h)
            if cands is None:
                heads[h] = [i]
            else:
                cands.append(i)
                if len(cands) > MAX_CHAIN:
                    del cands[:-MAX_CHAIN]
        if best_len >= MIN_MATCH:
            bw.write(1, 1)
            bw.write(best_dist, 16)
            if best_len <= 34:
                bw.write(best_len - MIN_MATCH, 5)
            else:
                bw.write(31, 5)
                bw.write(min(65535, best_len - 35), 16)
            # 为匹配区间内的后续位置补少量哈希，改善后续匹配
            end = min(n - MIN_MATCH, i + min(best_len, 32))
            for p in range(i + 1, end + 1):
                hp = _hash4(data, p)
                cp = heads.get(hp)
                if cp is None:
                    heads[hp] = [p]
                else:
                    cp.append(p)
                    if len(cp) > MAX_CHAIN:
                        del cp[:-MAX_CHAIN]
            i += best_len
        else:
            bw.write(0, 1)
            bw.write(data[i], 8)
            i += 1
    return bw.finish()


def lzss_decompress(payload: bytes, orig_len: int) -> bytes:
    if orig_len < 0 or orig_len > (1 << 32):
        raise SuperCompressError("非法原始长度")
    br = _BitReader(payload)
    out = bytearray()
    while len(out) < orig_len:
        flag = br.read(1)
        if flag == 0:
            out.append(br.read(8))
        else:
            dist = br.read(16)
            code = br.read(5)
            if code == 31:
                ln = br.read(16) + 35
            else:
                ln = code + MIN_MATCH
            if dist <= 0 or dist > len(out):
                raise SuperCompressError("匹配距离越界（压缩流损坏）")
            if len(out) + ln > orig_len:
                raise SuperCompressError("匹配长度越界（压缩流损坏）")
            start = len(out) - dist
            if dist >= ln:
                out.extend(out[start:start + ln])
            else:
                for k in range(ln):
                    out.append(out[start + k])
    return bytes(out)


def _compress_chunk(raw: bytes) -> tuple[int, bytes]:
    if not raw:
        return CODEC_STORE, b""
    packed = lzss_compress(raw)
    # 小数据/不可压：自研 LZSS 需至少节省 8 字节才采用，否则原样存储
    if len(packed) + 8 < len(raw):
        return CODEC_LZSS, packed
    return CODEC_STORE, raw


def _decompress_chunk(codec: int, payload: bytes, orig_len: int) -> bytes:
    if codec == CODEC_STORE:
        if len(payload) != orig_len:
            raise SuperCompressError("原样块长度不一致")
        return payload
    if codec == CODEC_LZSS:
        data = lzss_decompress(payload, orig_len)
        if len(data) != orig_len:
            raise SuperCompressError("LZSS 解压长度不一致")
        return data
    raise SuperCompressError(f"未知块编码：{codec}")


def compress_bytes(data: bytes, *, chunk_size: int = DEFAULT_CHUNK) -> bytes:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("compress_bytes 需要 bytes")
    raw = bytes(data)
    cs = max(1024, int(chunk_size))
    digest = hashlib.sha256(raw).digest()
    chunks = bytearray()
    count = 0
    for off in range(0, len(raw), cs) or [0]:
        block = raw[off:off + cs]
        codec, payload = _compress_chunk(block)
        chunks += CHUNK_HDR.pack(codec, len(block), len(payload))
        chunks += payload
        count += 1
    header = HEADER_STRUCT.pack(MAGIC, VERSION, len(raw), digest, cs)
    return bytes(header + chunks)


def is_amsc(data_or_path: bytes | str | os.PathLike) -> bool:
    if isinstance(data_or_path, (bytes, bytearray, memoryview)):
        return bytes(data_or_path[:5]) == MAGIC
    try:
        with open(str(data_or_path), "rb") as f:
            return f.read(5) == MAGIC
    except Exception:
        return False


def decompress_bytes(blob: bytes, *, verify: bool = True) -> bytes:
    data = bytes(blob)
    if len(data) < HEADER_STRUCT.size:
        raise SuperCompressError("不是有效的 AMSC1 容器（太短）")
    magic, ver, orig_size, digest, cs = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise SuperCompressError("魔数不匹配：不是 AMSC1 容器")
    if ver != VERSION:
        raise SuperCompressError(f"不支持的 AMSC1 版本：{ver}")
    if orig_size > (1 << 40):
        raise SuperCompressError("原始文件过大")
    pos = HEADER_STRUCT.size
    out = bytearray()
    while len(out) < orig_size:
        if pos + CHUNK_HDR.size > len(data):
            raise SuperCompressError("分块头不完整")
        codec, olen, plen = CHUNK_HDR.unpack_from(data, pos)
        pos += CHUNK_HDR.size
        if olen > orig_size - len(out) or plen > len(data) - pos:
            raise SuperCompressError("分块长度非法")
        payload = data[pos:pos + plen]
        pos += plen
        out.extend(_decompress_chunk(codec, payload, olen))
    if verify and hashlib.sha256(bytes(out)).digest() != digest:
        raise SuperCompressError("SHA-256 校验失败：容器已损坏或被篡改")
    return bytes(out)


def inspect_bytes(blob: bytes) -> dict:
    data = bytes(blob)
    if len(data) < HEADER_STRUCT.size:
        raise SuperCompressError("不是有效的 AMSC1 容器（太短）")
    magic, ver, orig_size, digest, cs = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise SuperCompressError("魔数不匹配：不是 AMSC1 容器")
    pos = HEADER_STRUCT.size
    chunks = 0
    codecs = {CODEC_STORE: 0, CODEC_LZSS: 0}
    while pos + CHUNK_HDR.size <= len(data):
        codec, olen, plen = CHUNK_HDR.unpack_from(data, pos)
        pos += CHUNK_HDR.size + plen
        chunks += 1
        codecs[codec] = codecs.get(codec, 0) + 1
    if pos != len(data):
        raise SuperCompressError("容器尾部长度不一致")
    comp_size = len(data)
    return {"format": "AMSC1", "version": ver, "original_size": orig_size,
            "compressed_size": comp_size,
            "ratio": round(comp_size / orig_size, 4) if orig_size else 0.0,
            "saved_bytes": max(0, orig_size - comp_size),
            "saved_pct": round((1 - comp_size / orig_size) * 100, 2) if orig_size else 0.0,
            "sha256": digest.hex(), "chunk_size": cs, "chunks": chunks,
            "chunk_codecs": {"store": codecs.get(CODEC_STORE, 0), "lzss": codecs.get(CODEC_LZSS, 0)}}


def inspect(path_or_blob: str | os.PathLike | bytes) -> dict:
    if isinstance(path_or_blob, (bytes, bytearray, memoryview)):
        info = inspect_bytes(path_or_blob)
        info["path"] = None
        return info
    p = Path(path_or_blob)
    info = inspect_bytes(p.read_bytes())
    info["path"] = str(p.resolve())
    return info


def compress_file(src: str | os.PathLike, dst: Optional[str | os.PathLike] = None,
                  *, remove_original: bool = False, chunk_size: int = DEFAULT_CHUNK,
                  verify: bool = True) -> dict:
    sp = Path(src)
    if not sp.is_file():
        raise SuperCompressError(f"文件不存在：{sp}")
    raw = sp.read_bytes()
    blob = compress_bytes(raw, chunk_size=chunk_size)
    if verify:
        back = decompress_bytes(blob)
        if back != raw:
            raise SuperCompressError("压缩自检失败：解压内容不一致")
    dp = Path(dst) if dst is not None else Path(str(sp) + ".amsc")
    dp.parent.mkdir(parents=True, exist_ok=True)
    dp.write_bytes(blob)
    if remove_original and sp.resolve() != dp.resolve():
        sp.unlink()
    return {"ok": True, "src": str(sp.resolve()), "dst": str(dp.resolve()),
            "original_size": len(raw), "compressed_size": len(blob),
            "saved_bytes": max(0, len(raw) - len(blob)),
            "ratio": round(len(blob) / len(raw), 4) if raw else 0.0,
            "removed_original": bool(remove_original and not sp.exists()),
            "sha256": hashlib.sha256(raw).hexdigest()}


def decompress_file(src: str | os.PathLike, dst: Optional[str | os.PathLike] = None,
                    *, remove_original: bool = False, verify: bool = True) -> dict:
    sp = Path(src)
    if not sp.is_file():
        raise SuperCompressError(f"文件不存在：{sp}")
    blob = sp.read_bytes()
    raw = decompress_bytes(blob, verify=verify)
    if dst is not None:
        dp = Path(dst)
    elif str(sp).endswith(".amsc"):
        dp = Path(str(sp)[:-5])
    else:
        dp = Path(str(sp) + ".out")
    dp.parent.mkdir(parents=True, exist_ok=True)
    dp.write_bytes(raw)
    if remove_original and sp.resolve() != dp.resolve():
        sp.unlink()
    return {"ok": True, "src": str(sp.resolve()), "dst": str(dp.resolve()),
            "original_size": len(raw), "compressed_size": len(blob)}


def compress_path(path: str | os.PathLike, dst: Optional[str | os.PathLike] = None,
                  *, recursive: bool = True, remove_original: bool = False,
                  min_bytes: int = 0, exclude_suffix: Iterable[str] = (".amsc",)) -> dict:
    p = Path(path)
    ex = tuple(exclude_suffix)
    if p.is_file():
        return compress_file(p, dst, remove_original=remove_original)
    if not p.is_dir():
        raise SuperCompressError(f"路径不存在：{p}")
    files = sorted(p.rglob("*") if recursive else p.glob("*"))
    results, total_o, total_c = [], 0, 0
    for f in files:
        if not f.is_file() or f.name.endswith(ex):
            continue
        if f.stat().st_size < int(min_bytes):
            continue
        r = compress_file(f, remove_original=remove_original)
        results.append(r)
        total_o += int(r["original_size"])
        total_c += int(r["compressed_size"])
    return {"ok": True, "root": str(p.resolve()), "files": len(results),
            "original_size": total_o, "compressed_size": total_c,
            "saved_bytes": max(0, total_o - total_c),
            "ratio": round(total_c / total_o, 4) if total_o else 0.0,
            "details": results}


def compact_directory(directory: str | os.PathLike, *, suffix: Iterable[str] = (".bmp", ".wav", ".jsonl", ".log"),
                      min_bytes: int = 4096, older_than_s: float = 0.0, recursive: bool = True,
                      remove_original: bool = True, dry_run: bool = False,
                      verify: bool = True) -> dict:
    """把目录里的缓存/旧产物无损压成 .amsc（校验通过后才删除原文件），低配腾空间。"""
    root = Path(directory)
    if not root.is_dir():
        return {"ok": True, "root": str(root), "files": 0, "original_size": 0, "compressed_size": 0,
                "saved_bytes": 0, "skipped": 0, "dry_run": dry_run, "details": []}
    exts = tuple(s.lower() for s in suffix)
    now = time.time()
    details, skipped = [], 0
    total_o = total_c = 0
    candidates = sorted(root.rglob("*") if recursive else root.glob("*"))
    for f in candidates:
        if not f.is_file() or f.name.lower().endswith(".amsc"):
            continue
        if exts and f.suffix.lower() not in exts:
            continue
        st = f.stat()
        if st.st_size < int(min_bytes) or (older_than_s > 0 and now - st.st_mtime < float(older_than_s)):
            skipped += 1
            continue
        if (Path(str(f) + ".amsc")).exists():
            skipped += 1
            continue
        try:
            if dry_run:
                raw = f.read_bytes()
                blob = compress_bytes(raw)
                ok = len(blob) < len(raw)
                item = {"ok": ok, "src": str(f.resolve()), "dst": str(f) + ".amsc",
                        "original_size": len(raw), "compressed_size": len(blob),
                        "saved_bytes": max(0, len(raw) - len(blob)),
                        "ratio": round(len(blob) / len(raw), 4) if raw else 0.0,
                        "dry_run": True}
            else:
                # 不可压或收益极小的文件不转换，避免白占空间
                raw = f.read_bytes()
                blob = compress_bytes(raw)
                if len(blob) + 16 >= len(raw):
                    skipped += 1
                    continue
                if verify and decompress_bytes(blob) != raw:
                    raise SuperCompressError("压缩校验失败，跳过删除原文件")
                dp = Path(str(f) + ".amsc")
                dp.write_bytes(blob)
                if verify:
                    # 再验证落盘文件可完整解压后，才删除原文件
                    if hashlib.sha256(decompress_bytes(dp.read_bytes())).digest() != hashlib.sha256(raw).digest():
                        dp.unlink(missing_ok=True)
                        raise SuperCompressError("落盘解压校验失败")
                if remove_original:
                    f.unlink()
                item = {"ok": True, "src": str(f.resolve()), "dst": str(dp.resolve()),
                        "original_size": len(raw), "compressed_size": len(blob),
                        "saved_bytes": max(0, len(raw) - len(blob)),
                        "ratio": round(len(blob) / len(raw), 4) if raw else 0.0,
                        "removed_original": bool(remove_original and not f.exists()),
                        "dry_run": False}
            details.append(item)
            if item.get("ok"):
                total_o += int(item["original_size"])
                total_c += int(item["compressed_size"])
            else:
                skipped += 1
        except Exception as exc:
            skipped += 1
            details.append({"ok": False, "src": str(f.resolve()), "error": f"{type(exc).__name__}: {exc}"})
    return {"ok": True, "root": str(root), "files": sum(1 for d in details if d.get("ok")),
            "original_size": total_o, "compressed_size": total_c,
            "saved_bytes": max(0, total_o - total_c),
            "ratio": round(total_c / total_o, 4) if total_o else 0.0,
            "skipped": skipped, "dry_run": dry_run, "details": details}


def status() -> dict:
    return {"ok": True, "version": COMPRESS_VERSION, "format": "AMSC1",
            "algorithm": "自研 64KB 窗口 LZSS（位级打包 + 哈希链 + 长匹配扩展）+ 分块容器 + SHA-256",
            "window": WINDOW, "min_match": MIN_MATCH, "chunk_size": DEFAULT_CHUNK,
            "dependencies": "仅 Python 标准库（无 zlib/lzma/zstd 第三方依赖）",
            "boundary": "面向低配节省空间的无损压缩，不等同于 zstd/lzma 压缩率/速度；不提升模型能力"}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="amika-supercompress", description="Amika 自研超级压缩 AMSC1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_c = sub.add_parser("compress", help="压缩文件")
    p_c.add_argument("src"); p_c.add_argument("--dst"); p_c.add_argument("--remove", action="store_true")
    p_d = sub.add_parser("decompress", help="解压文件")
    p_d.add_argument("src"); p_d.add_argument("--dst"); p_d.add_argument("--remove", action="store_true")
    p_i = sub.add_parser("inspect", help="查看容器信息")
    p_i.add_argument("src")
    p_k = sub.add_parser("compact", help="压缩目录里的缓存/旧产物")
    p_k.add_argument("dir"); p_k.add_argument("--min-bytes", type=int, default=4096)
    p_k.add_argument("--older-than", type=float, default=0.0, help="只处理超过 N 秒的旧文件")
    p_k.add_argument("--keep", action="store_true", help="保留原文件（不删除）")
    p_k.add_argument("--dry-run", action="store_true")
    p_s = sub.add_parser("status", help="算法状态")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "compress":
            out = compress_file(args.src, args.dst, remove_original=args.remove)
        elif args.cmd == "decompress":
            out = decompress_file(args.src, args.dst, remove_original=args.remove)
        elif args.cmd == "inspect":
            out = inspect(args.src)
        elif args.cmd == "compact":
            out = compact_directory(args.dir, min_bytes=args.min_bytes, older_than_s=args.older_than,
                                    remove_original=not args.keep, dry_run=args.dry_run)
        else:
            out = status()
    except Exception as exc:
        print(f"错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())