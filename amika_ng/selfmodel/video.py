"""Amika 自研 MP4/ISOBMFF 容器解析与 MJPEG 视频帧解码（纯标准库 + 自研 JPEG 解码器）。

能力边界：
- 纯标准库解析 MP4 box 结构、ftyp/mvhd/tkhd/mdhd/hdlr/stsd/stts/stsc/stsz/stco/co64/stss；
- 支持从 MP4 中提取 MJPEG/JPEG 样本帧并交给 ``decode_jpeg_bytes`` 解码（基线/渐进式均可）；
- H.264/H.265/AV1 等压缩视频通过可选 FFmpeg 后端解码（系统 ffmpeg、AMIKA_FFMPEG
  或 imageio_ffmpeg 自带二进制）；未安装时明确报错，不宣称内置纯 NumPy 压缩视频解码器。
"""
import os
import shutil
import struct
import subprocess
import tempfile
from typing import List, Optional, Tuple

import numpy as np

from .media import decode_jpeg_bytes, decode_png_bytes

_CONTAINER_BOXES = {
    b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf",
    b"mvex", b"moof", b"traf", b"mfra", b"udta", b"ilst",
}


def _iter_boxes(data: bytes, start: int, end: int) -> List[Tuple[bytes, int, int, int]]:
    boxes = []
    pos = start
    end = min(end, len(data))
    while pos + 8 <= end:
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                raise ValueError("MP4 box 扩展长度头不完整")
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise ValueError(f"MP4 box 长度非法: type={typ!r} size={size}")
        boxes.append((typ, pos + header, pos + size, pos))
        pos += size
    return boxes


def _first_box(data: bytes, start: int, end: int, typ: bytes) -> Optional[Tuple[int, int, int]]:
    for t, ps, pe, bs in _iter_boxes(data, start, end):
        if t == typ:
            return ps, pe, bs
    return None


def _boxes_of(data: bytes, start: int, end: int, typ: bytes) -> List[Tuple[int, int, int]]:
    return [(ps, pe, bs) for t, ps, pe, bs in _iter_boxes(data, start, end) if t == typ]


def _parse_mvhd(payload: bytes) -> tuple:
    if len(payload) < 20:
        return 0, 0
    version = payload[0]
    if version == 1:
        if len(payload) < 32:
            return 0, 0
        timescale = struct.unpack(">I", payload[20:24])[0]
        duration = struct.unpack(">Q", payload[24:32])[0]
    else:
        timescale = struct.unpack(">I", payload[12:16])[0]
        duration = struct.unpack(">I", payload[16:20])[0]
    return timescale, duration


def _parse_tkhd(payload: bytes) -> dict:
    version = payload[0] if payload else 0
    track_id = 0
    if version == 1 and len(payload) >= 36:
        track_id = struct.unpack(">I", payload[20:24])[0]
    elif len(payload) >= 24:
        track_id = struct.unpack(">I", payload[12:16])[0]
    width = height = 0
    if len(payload) >= 8:
        width = struct.unpack(">I", payload[-8:-4])[0] / 65536.0
        height = struct.unpack(">I", payload[-4:])[0] / 65536.0
    return {"track_id": track_id, "width": width, "height": height}


def _parse_mdhd(payload: bytes) -> tuple:
    if len(payload) < 20:
        return 0, 0
    version = payload[0]
    if version == 1:
        if len(payload) < 32:
            return 0, 0
        timescale = struct.unpack(">I", payload[20:24])[0]
        duration = struct.unpack(">Q", payload[24:32])[0]
    else:
        timescale = struct.unpack(">I", payload[12:16])[0]
        duration = struct.unpack(">I", payload[16:20])[0]
    return timescale, duration


def _parse_hdlr(payload: bytes) -> str:
    if len(payload) < 12:
        return ""
    return payload[8:12].decode("ascii", "replace")


def _parse_stsd(payload: bytes) -> list:
    entries = []
    if len(payload) < 8:
        return entries
    count = struct.unpack(">I", payload[4:8])[0]
    pos = 8
    for _ in range(min(count, 64)):
        if pos + 8 > len(payload):
            break
        size = struct.unpack(">I", payload[pos:pos + 4])[0]
        fmt = payload[pos + 4:pos + 8]
        if size < 8 or pos + size > len(payload):
            break
        width = height = 0
        if size >= 36:
            width = struct.unpack(">H", payload[pos + 32:pos + 34])[0]
            height = struct.unpack(">H", payload[pos + 34:pos + 36])[0]
        entries.append({
            "format": fmt.decode("ascii", "replace"),
            "width": width, "height": height,
            "entry_size": size,
        })
        pos += size
    return entries


def _parse_stts(payload: bytes) -> list:
    if len(payload) < 8:
        return []
    count = struct.unpack(">I", payload[4:8])[0]
    entries = []
    pos = 8
    for _ in range(count):
        if pos + 8 > len(payload):
            break
        sample_count, sample_delta = struct.unpack(">II", payload[pos:pos + 8])
        entries.append((sample_count, sample_delta))
        pos += 8
    return entries


def _parse_stsc(payload: bytes) -> list:
    if len(payload) < 8:
        return []
    count = struct.unpack(">I", payload[4:8])[0]
    entries = []
    pos = 8
    for _ in range(count):
        if pos + 12 > len(payload):
            break
        first_chunk, samples_per_chunk, desc = struct.unpack(">III", payload[pos:pos + 12])
        entries.append((first_chunk, samples_per_chunk, desc))
        pos += 12
    return entries


def _parse_stsz_or_stz2(payload: bytes) -> list:
    if len(payload) < 12:
        return []
    sample_size, sample_count = struct.unpack(">II", payload[4:12])
    if sample_size != 0:
        return [sample_size] * sample_count
    sizes = []
    pos = 12
    for _ in range(sample_count):
        if pos + 4 > len(payload):
            break
        sizes.append(struct.unpack(">I", payload[pos:pos + 4])[0])
        pos += 4
    return sizes


def _parse_stz2(payload: bytes) -> list:
    if len(payload) < 12:
        return []
    field_size = payload[7]
    sample_count = struct.unpack(">I", payload[8:12])[0]
    if field_size not in (4, 8, 16):
        raise ValueError(f"stz2 field_size={field_size} 不受支持")
    pos = 12
    sizes = []
    if field_size == 4:
        for i in range(sample_count):
            if pos + i // 2 >= len(payload):
                break
            b = payload[pos + i // 2]
            sizes.append((b >> 4) if i % 2 == 0 else (b & 0x0F))
    elif field_size == 8:
        for i in range(sample_count):
            if pos + i >= len(payload):
                break
            sizes.append(payload[pos + i])
    else:
        for i in range(sample_count):
            if pos + 2 * i + 2 > len(payload):
                break
            sizes.append(struct.unpack(">H", payload[pos + 2 * i:pos + 2 * i + 2])[0])
    return sizes


def _parse_chunk_offsets(payload: bytes, wide: bool) -> list:
    if len(payload) < 8:
        return []
    count = struct.unpack(">I", payload[4:8])[0]
    offsets = []
    pos = 8
    step = 8 if wide else 4
    for _ in range(count):
        if pos + step > len(payload):
            break
        offsets.append(struct.unpack(">Q" if wide else ">I", payload[pos:pos + step])[0])
        pos += step
    return offsets


def _parse_stss(payload: bytes) -> list:
    if len(payload) < 8:
        return []
    count = struct.unpack(">I", payload[4:8])[0]
    pos = 8
    samples = []
    for _ in range(count):
        if pos + 4 > len(payload):
            break
        samples.append(struct.unpack(">I", payload[pos:pos + 4])[0])
        pos += 4
    return samples


def _parse_stbl(data: bytes, start: int, end: int) -> dict:
    stbl = _first_box(data, start, end, b"stbl")
    result = {
        "entries": [], "stts": [], "stsc": [], "sizes": [], "offsets": [], "sync": [],
    }
    if stbl is None:
        return result
    ps, pe, _ = stbl
    for typ, s, e, _ in _iter_boxes(data, ps, pe):
        payload = data[s:e]
        if typ == b"stsd":
            result["entries"] = _parse_stsd(payload)
        elif typ == b"stts":
            result["stts"] = _parse_stts(payload)
        elif typ == b"stsc":
            result["stsc"] = _parse_stsc(payload)
        elif typ == b"stsz":
            result["sizes"] = _parse_stsz_or_stz2(payload)
        elif typ == b"stz2":
            result["sizes"] = _parse_stz2(payload)
        elif typ == b"stco":
            result["offsets"] = _parse_chunk_offsets(payload, wide=False)
        elif typ == b"co64":
            result["offsets"] = _parse_chunk_offsets(payload, wide=True)
        elif typ == b"stss":
            result["sync"] = _parse_stss(payload)
    return result


def _build_samples(stbl: dict) -> list:
    sizes = stbl["sizes"]
    offsets = stbl["offsets"]
    stsc = sorted(stbl["stsc"], key=lambda x: x[0])
    if not sizes or not offsets or not stsc:
        return []
    sync = set(stbl["sync"]) if stbl["sync"] else None
    samples = []
    sample_idx = 0
    eidx = 0
    spc = stsc[0][1]
    for chunk_no, chunk_offset in enumerate(offsets, start=1):
        while eidx + 1 < len(stsc) and chunk_no >= stsc[eidx + 1][0]:
            eidx += 1
            spc = stsc[eidx][1]
        pos = chunk_offset
        for _ in range(spc):
            if sample_idx >= len(sizes):
                break
            size = sizes[sample_idx]
            samples.append({
                "index": sample_idx,
                "offset": pos,
                "size": size,
                "key": (sync is None or (sample_idx + 1) in sync),
            })
            pos += size
            sample_idx += 1
        if sample_idx >= len(sizes):
            break
    return samples


def _parse_trak(data: bytes, start: int, end: int) -> Optional[dict]:
    tkhd_box = _first_box(data, start, end, b"tkhd")
    mdia = _first_box(data, start, end, b"mdia")
    if mdia is None:
        return None
    tkhd = _parse_tkhd(data[tkhd_box[0]:tkhd_box[1]]) if tkhd_box else {}
    mps, mpe, _ = mdia
    mdhd_box = _first_box(data, mps, mpe, b"mdhd")
    hdlr_box = _first_box(data, mps, mpe, b"hdlr")
    minf_box = _first_box(data, mps, mpe, b"minf")
    timescale, duration = _parse_mdhd(data[mdhd_box[0]:mdhd_box[1]]) if mdhd_box else (0, 0)
    handler = _parse_hdlr(data[hdlr_box[0]:hdlr_box[1]]) if hdlr_box else ""
    stbl = {"entries": [], "stts": [], "stsc": [], "sizes": [], "offsets": [], "sync": []}
    if minf_box:
        stbl = _parse_stbl(data, minf_box[0], minf_box[1])
    entry = stbl["entries"][0] if stbl["entries"] else {}
    width = float(entry.get("width") or tkhd.get("width") or 0)
    height = float(entry.get("height") or tkhd.get("height") or 0)
    samples = _build_samples(stbl)
    keyframes = sum(1 for s in samples if s["key"])
    return {
        "track_id": int(tkhd.get("track_id") or 0),
        "handler": handler,
        "codec": entry.get("format", ""),
        "width": int(round(width)),
        "height": int(round(height)),
        "timescale": int(timescale),
        "duration": int(duration),
        "duration_sec": (duration / timescale) if timescale else 0.0,
        "sample_count": len(samples),
        "keyframe_count": keyframes,
        "samples": samples,
    }


def demux_mp4_bytes(data: bytes) -> dict:
    """解析 MP4/ISOBMFF 容器并返回完整轨道与样本表（不解码压缩视频像素）。"""
    if len(data) < 12:
        raise ValueError("不是有效的 MP4/ISOBMFF 文件（长度不足）")
    top = _iter_boxes(data, 0, len(data))
    if not any(t in (b"ftyp", b"moov") for t, _, _, _ in top):
        raise ValueError("不是 MP4/ISOBMFF 文件：缺少 ftyp/moov box")
    major_brand = ""
    minor_version = 0
    compatible = []
    moov = None
    for typ, ps, pe, _ in top:
        if typ == b"ftyp" and pe - ps >= 8:
            major_brand = data[ps:ps + 4].decode("ascii", "replace")
            minor_version = struct.unpack(">I", data[ps + 4:ps + 8])[0]
            for i in range(ps + 8, pe - 3, 4):
                compatible.append(data[i:i + 4].decode("ascii", "replace"))
        elif typ == b"moov" and moov is None:
            moov = (ps, pe)
    if moov is None:
        raise ValueError("MP4 缺少 moov box")
    mps, mpe = moov
    mvhd_box = _first_box(data, mps, mpe, b"mvhd")
    mvhd = _parse_mvhd(data[mvhd_box[0]:mvhd_box[1]]) if mvhd_box else (0, 0)
    timescale, duration = mvhd
    tracks = []
    for ps, pe, _ in _boxes_of(data, mps, mpe, b"trak"):
        track = _parse_trak(data, ps, pe)
        if track is not None:
            tracks.append(track)
    return {
        "format": "mp4",
        "major_brand": major_brand,
        "minor_version": minor_version,
        "compatible_brands": compatible,
        "timescale": int(timescale),
        "duration": int(duration),
        "duration_sec": (duration / timescale) if timescale else 0.0,
        "track_count": len(tracks),
        "tracks": tracks,
    }


def inspect_mp4_bytes(data: bytes) -> dict:
    """解析 MP4 元数据摘要（不含逐样本表，便于快速检查编码与尺寸）。"""
    info = demux_mp4_bytes(data)
    return {
        "format": info["format"],
        "major_brand": info["major_brand"],
        "minor_version": info["minor_version"],
        "compatible_brands": info["compatible_brands"],
        "timescale": info["timescale"],
        "duration": info["duration"],
        "duration_sec": info["duration_sec"],
        "track_count": info["track_count"],
        "tracks": [
            {k: v for k, v in t.items() if k != "samples"}
            for t in info["tracks"]
        ],
    }


def _video_tracks(info: dict) -> List[dict]:
    return [
        t for t in info["tracks"]
        if t["handler"] == "vide" or (t["width"] > 0 and t["height"] > 0 and t["codec"])
    ]


def _resolve_ffmpeg_candidate(value: str) -> str:
    if not value:
        return ""
    if os.path.dirname(value):
        return value if os.path.isfile(value) else ""
    found = shutil.which(value)
    if found:
        return found
    return value if os.path.isfile(value) else ""


def ffmpeg_backend_status() -> dict:
    """探测可选 FFmpeg 视频解码后端（不联网、不安装，只报告真实可用性）。"""
    candidates = []
    env_value = os.environ.get("AMIKA_FFMPEG", "").strip()
    if env_value:
        candidates.append((env_value, "env:AMIKA_FFMPEG"))
    candidates.append(("ffmpeg", "system_path"))
    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe:
            candidates.append((exe, "imageio_ffmpeg"))
    except Exception:
        pass
    seen = set()
    searched = []
    for raw, source in candidates:
        resolved = _resolve_ffmpeg_candidate(raw)
        if not resolved or resolved in seen:
            searched.append(raw)
            continue
        seen.add(resolved)
        searched.append(resolved)
        try:
            proc = subprocess.run(
                [resolved, "-version"], capture_output=True, timeout=10, check=False)
        except Exception:
            continue
        if proc.returncode != 0:
            continue
        out = proc.stdout.decode("utf-8", "replace")
        version = out.splitlines()[0].strip() if out.strip() else ""
        return {
            "available": True,
            "path": resolved,
            "source": source,
            "version": version,
            "searched": searched,
        }
    return {
        "available": False,
        "path": "",
        "source": "",
        "version": "",
        "searched": searched,
    }


def video_backend_status() -> dict:
    """返回 MP4/视频解码能力矩阵：纯 NumPy 路径与可选 FFmpeg 路径分开如实报告。"""
    ff = ffmpeg_backend_status()
    return {
        "native_mp4_demux": True,
        "native_mjpeg_frames": True,
        "native_h264_h265_pixel_decode": False,
        "ffmpeg": ff,
        "compressed_video_decode": "ffmpeg" if ff["available"] else "unavailable",
        "backend": "ffmpeg_available" if ff["available"] else "native_mjpeg_only",
    }


def _decode_png_stream(blob: bytes) -> List[np.ndarray]:
    signature = b"\x89PNG\r\n\x1a\n"
    frames = []
    pos = 0
    n = len(blob)
    while pos < n:
        start = blob.find(signature, pos)
        if start < 0:
            break
        p = start + len(signature)
        has_iend = False
        while p + 12 <= n:
            length = struct.unpack(">I", blob[p:p + 4])[0]
            typ = blob[p + 4:p + 8]
            p += 12 + length
            if p > n:
                raise ValueError("FFmpeg 输出的 PNG 流被截断")
            if typ == b"IEND":
                has_iend = True
                break
        if not has_iend:
            raise ValueError("FFmpeg 输出的 PNG 流缺少 IEND")
        frames.append(decode_png_bytes(blob[start:p]))
        pos = p
    return frames


def _run_ffmpeg_png(exe: str, input_path: str, track_index: int,
                    max_frames: Optional[int], timeout: float) -> bytes:
    base = [
        exe, "-v", "error", "-nostdin", "-y", "-i", input_path,
        "-map", f"0:v:{int(track_index)}", "-an", "-sn", "-dn",
    ]
    if max_frames is not None:
        base += ["-frames:v", str(int(max_frames))]
    attempts = [
        ["-fps_mode", "passthrough"],
        ["-vsync", "0"],
        [],
    ]
    last_err = ""
    for fps_args in attempts:
        cmd = base + fps_args + ["-c:v", "png", "-f", "image2pipe", "pipe:1"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"FFmpeg 视频解码超时（>{timeout}s）") from exc
        if proc.returncode == 0:
            return proc.stdout
        err = proc.stderr.decode("utf-8", "replace").strip()
        last_err = err or f"exit={proc.returncode}"
        low = err.lower()
        option_error = any(key in low for key in (
            "unrecognized option", "option not found", "no such option",
            "error setting option", "option fps_mode", "option vsync",
            "not found", "unknown option",
        ))
        if fps_args and option_error:
            continue
        break
    raise ValueError(f"FFmpeg 解码失败: {last_err[-600:]}")


def _decode_mp4_with_ffmpeg(data: bytes, track_index: int,
                            max_frames: Optional[int], timeout: float) -> List[np.ndarray]:
    status = ffmpeg_backend_status()
    if not status["available"]:
        raise ValueError(
            "FFmpeg 视频解码后端不可用：未找到系统 ffmpeg、AMIKA_FFMPEG 或 imageio_ffmpeg 自带二进制"
        )
    if max_frames is not None:
        max_frames = int(max_frames)
        if max_frames < 0:
            raise ValueError("max_frames 不能为负数")
        if max_frames == 0:
            return []
    fd, tmp_path = tempfile.mkstemp(prefix="amika_video_", suffix=".mp4")
    try:
        os.close(fd)
        with open(tmp_path, "wb") as f:
            f.write(data)
        png_stream = _run_ffmpeg_png(
            status["path"], tmp_path, track_index, max_frames, float(timeout))
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    frames = _decode_png_stream(png_stream)
    if not frames:
        raise ValueError("FFmpeg 未输出任何视频帧")
    return frames


def _decode_mp4_native(data: bytes, vt: dict,
                       max_frames: Optional[int]) -> List[np.ndarray]:
    samples = vt["samples"]
    if max_frames is not None:
        max_frames = int(max_frames)
        if max_frames < 0:
            raise ValueError("max_frames 不能为负数")
        samples = samples[:max_frames]
    frames = []
    for s in samples:
        start, size = s["offset"], s["size"]
        if start < 0 or start + size > len(data):
            raise ValueError("MP4 样本偏移越界")
        raw = data[start:start + size]
        if raw[:2] == b"\xff\xd8":
            frames.append(decode_jpeg_bytes(raw))
        else:
            raise ValueError(
                f"MP4 视频轨 codec={vt['codec']!r} 的样本不是 JPEG/MJPEG 帧；"
                "当前纯 NumPy 主核心不内置 H.264/H.265/AV1 等压缩视频像素解码器"
            )
    return frames


def decode_mp4_frames(data: bytes, track: int = 0, max_frames: Optional[int] = None,
                      backend: str = "auto", timeout: float = 60.0) -> List[np.ndarray]:
    """解码 MP4 视频轨为 uint8 (H,W,C) 帧列表。

    :param track: 视频轨索引（仅统计 handler == "vide" 的轨道），默认 0。
    :param max_frames: 最多返回帧数；None 表示全部。
    :param backend: ``"auto"``（MJPEG 优先纯 NumPy，其余走可选 FFmpeg）、
                    ``"native"``（只允许纯 NumPy MJPEG/JPEG）、
                    ``"ffmpeg"``（强制可选 FFmpeg 后端）。
    :param timeout: FFmpeg 子进程超时秒数。
    """
    if backend not in ("auto", "native", "ffmpeg"):
        raise ValueError("backend 仅支持 'auto'、'native' 或 'ffmpeg'")
    info = demux_mp4_bytes(data)
    video_tracks = _video_tracks(info)
    if not video_tracks:
        raise ValueError("MP4 中没有视频轨")
    if not (0 <= int(track) < len(video_tracks)):
        raise ValueError(f"MP4 视频轨索引越界: {track}（共 {len(video_tracks)} 条）")
    track_index = int(track)
    vt = video_tracks[track_index]
    if backend == "native":
        return _decode_mp4_native(data, vt, max_frames)
    if backend == "ffmpeg":
        return _decode_mp4_with_ffmpeg(data, track_index, max_frames, timeout)
    # auto：样本本身是 JPEG/MJPEG 时优先纯 NumPy；否则尝试可选 FFmpeg
    samples = vt["samples"]
    first_raw = b""
    if samples:
        s0 = samples[0]
        if 0 <= s0["offset"] <= s0["offset"] + s0["size"] <= len(data):
            first_raw = data[s0["offset"]:s0["offset"] + min(2, s0["size"])]
    if first_raw == b"\xff\xd8" or vt["codec"].lower() in ("mjpa", "jpeg", "dmb1"):
        try:
            return _decode_mp4_native(data, vt, max_frames)
        except ValueError:
            pass
    if ffmpeg_backend_status()["available"]:
        return _decode_mp4_with_ffmpeg(data, track_index, max_frames, timeout)
    raise ValueError(
        f"MP4 视频轨 codec={vt['codec']!r} 需要 H.264/H.265/AV1 等解码器；"
        "当前纯 NumPy 主核心不内置，且未找到可选 FFmpeg 后端（系统 ffmpeg、"
        "AMIKA_FFMPEG 或 imageio_ffmpeg 自带二进制均不可用）"
    )


def decode_mp4_first_frame(data: bytes, track: int = 0, backend: str = "auto",
                           timeout: float = 60.0) -> np.ndarray:
    frames = decode_mp4_frames(
        data, track=track, max_frames=1, backend=backend, timeout=timeout)
    if not frames:
        raise ValueError("MP4 视频轨没有可解码的帧")
    return frames[0]