import base64
import builtins
import io
import struct
import subprocess

import amika_ng  # noqa: F401  # 先加载项目私有 numpy
import numpy as np
import pytest

from amika_ng.selfmodel.media import (
    _webp_chunks,
    decode_jpeg_bytes,
    decode_webp_bytes,
    decode_webp_frames,
    encode_webp_animation_bytes,
    encode_webp_lossless_bytes,
    load_image,
    probe_webp_bytes,
    save_webp_animation,
    save_webp_lossless,
    webp_backend_status,
)
from amika_ng.selfmodel.webp_lossless import decode_vp8l_payload, encode_vp8l_payload
from amika_ng.selfmodel.webp_alpha import (
    decode_webp_alpha,
    inspect_vp8_bytes,
    parse_alph_header,
)
from amika_ng.selfmodel.video import (
    decode_mp4_first_frame,
    decode_mp4_frames,
    demux_mp4_bytes,
    ffmpeg_backend_status,
    inspect_mp4_bytes,
    video_backend_status,
)

# 由 Pillow(libjpeg) 生成的 16x16 小样本：同源图、相同质量 82、4:4:4
RGB_BASE = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/2wBDAQYGBgkICREJCREkGBQYJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCT/wAARCAAQABADAREAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDyLRfCWcfJj8KuMTqyjN/M7L/hEf8AiTXv7vrbSdv9k134OP76HqvzPvq2bf8ACZiNf+Xc/wD0lnc6L4R+7mPPpxXNGJ/OeT5ttdnXzeFfJ0K9Y7E/cPywzkbTkD3xn/6/StPruGwUo1sVNRimt313su702Wr6H6BWzKpLLMQqb15JeelnfqunXpvZ7H//2Q=="
)
RGB_PROG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/2wBDAQYGBgkICREJCREkGBQYJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCT/wgARCAAQABADAREAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAABQb/xAAaAQABBQEAAAAAAAAAAAAAAAADAQIEBQYH/9oADAMBAAIQAxAAAAGQUrMi/dFzld2g/8QAGhAAAgIDAAAAAAAAAAAAAAAAAwQAAREUI//aAAgBAQABBQIKk1OIVJauAf/EAB0RAAICAQUAAAAAAAAAAAAAAAAEAQIDEiRRcrH/2gAIAQMBAT8BUbLt7bJ1nwTbLs2lbJp4k//EABoRAQACAwEAAAAAAAAAAAAAAAEAAwIREyL/2gAIAQIBAT8BCUnsgTtXSmdron//xAAaEAEAAQUAAAAAAAAAAAAAAAAAAgEhMUJx/9oACAEBAAY/Ak7a1YT4/8QAHBAAAQMFAAAAAAAAAAAAAAAAAAEhMRFBYXHw/9oACAEBAAE/IcR0FiMV4yPnR//aAAwDAQACAAMAAAAQ0W//xAAcEQABBQADAAAAAAAAAAAAAAABABEhMUFhcfH/2gAIAQMBAT8Q51pepUOUAinuhi+jNy2NL//EAB0RAQAABgMAAAAAAAAAAAAAAAEAEBEhMUFRkbH/2gAIAQIBAT8Qg7E9kU4QTLvNDltgu6j/xAAdEAABAwUBAAAAAAAAAAAAAAARAAExIUFRYYHh/9oACAEBAAE/ECiPF1rWyuCxREbPsJYizbB9hf/Z"
)
GRAY_BASE = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/wAALCAAQABABAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/APItF8JZx8mPwrsv+ER/4k17+7620nb/AGTXc6L4R+7mPPpxXXzeFfJ0K9Y7E/cPywzkbTkD3xn/AOv0r//Z"
)
GRAY_PROG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBAUEBAYFBQUGBgYHCQ4JCQgICRINDQoOFRIWFhUSFBQXGiEcFxgfGRQUHScdHyIjJSUlFhwpLCgkKyEkJST/wgALCAAQABABAREA/8QAFQABAQAAAAAAAAAAAAAAAAAABQb/2gAIAQEAAAABkGXV/wD/xAAaEAACAgMAAAAAAAAAAAAAAAADBAABERQj/9oACAEBAAEFAgqTU4hUlq4B/8QAGhABAAEFAAAAAAAAAAAAAAAAAAIBITFCcf/aAAgBAQAGPwJO2tWE+P/EABwQAAEDBQAAAAAAAAAAAAAAAAABITERQWFx8P/aAAgBAQABPyHEdBYjFeMj50f/2gAIAQEAAAAQ3//EAB0QAAEDBQEAAAAAAAAAAAAAABEAATEhQVFhgeH/2gAIAQEAAT8QKI8XWtbK4LFERs+wliLNsH2F/9k="
)


def _box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ) + payload


def _make_mp4(samples, codec=b"mjpa", width=16, height=16):
    sample_sizes = [len(s) for s in samples]
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2mp41")
    mvhd = bytearray(100)
    mvhd[0] = 0
    mvhd[12:16] = struct.pack(">I", 1000)
    mvhd[16:20] = struct.pack(">I", 2000)
    tkhd = bytearray(84)
    tkhd[12:16] = struct.pack(">I", 1)
    tkhd[-8:-4] = struct.pack(">I", width << 16)
    tkhd[-4:] = struct.pack(">I", height << 16)
    mdhd = bytearray(24)
    mdhd[12:16] = struct.pack(">I", 1000)
    mdhd[16:20] = struct.pack(">I", 2000)
    hdlr = struct.pack(">I", 0) + struct.pack(">I", 0) + b"vide" + b"\x00" * 12 + b"VideoHandler\x00"
    entry = bytearray(86)
    entry[0:4] = struct.pack(">I", len(entry))
    entry[4:8] = codec
    entry[14:16] = struct.pack(">H", 1)
    entry[32:34] = struct.pack(">H", width)
    entry[34:36] = struct.pack(">H", height)
    stsd = _box(b"stsd", struct.pack(">II", 0, 1) + bytes(entry))
    stts = _box(b"stts", struct.pack(">III", 0, 1, len(samples)) + struct.pack(">I", 1000))
    stsc = _box(b"stsc", struct.pack(">IIIII", 0, 1, 1, len(samples), 1))
    stsz = _box(
        b"stsz",
        struct.pack(">II", 0, 0) + struct.pack(">I", len(samples))
        + b"".join(struct.pack(">I", s) for s in sample_sizes),
    )

    def build_moov(chunk_offset: int) -> bytes:
        stco = _box(b"stco", struct.pack(">II", 0, 1) + struct.pack(">I", chunk_offset))
        stbl = _box(b"stbl", stsd + stts + stsc + stsz + stco)
        minf = _box(b"minf", stbl)
        mdia = _box(b"mdia", _box(b"mdhd", bytes(mdhd)) + _box(b"hdlr", hdlr) + minf)
        trak = _box(b"trak", _box(b"tkhd", bytes(tkhd)) + mdia)
        return _box(b"moov", _box(b"mvhd", bytes(mvhd)) + trak)

    moov_dummy = build_moov(0)
    mdat_payload = b"".join(samples)
    data_offset = len(ftyp) + len(moov_dummy) + 8
    moov = build_moov(data_offset)
    assert len(moov) == len(moov_dummy)
    return ftyp + moov + _box(b"mdat", mdat_payload)


def test_progressive_jpeg_rgb_matches_baseline():
    base = decode_jpeg_bytes(RGB_BASE)
    prog = decode_jpeg_bytes(RGB_PROG)
    assert prog.shape == (16, 16, 3)
    assert prog.dtype == np.uint8
    assert np.array_equal(prog, base)


def test_progressive_jpeg_gray_matches_baseline():
    base = decode_jpeg_bytes(GRAY_BASE)
    prog = decode_jpeg_bytes(GRAY_PROG)
    assert prog.shape == (16, 16, 1)
    assert np.array_equal(prog, base)


def test_progressive_jpeg_subsampled_matches_our_baseline_decoder():
    pil = pytest.importorskip("PIL.Image")
    src = pil.open(io.BytesIO(RGB_BASE)).convert("RGB")
    base_buf, prog_buf = io.BytesIO(), io.BytesIO()
    src.save(base_buf, format="JPEG", quality=78, progressive=False, subsampling=2)
    src.save(prog_buf, format="JPEG", quality=78, progressive=True, subsampling=2)
    base = decode_jpeg_bytes(base_buf.getvalue())
    prog = decode_jpeg_bytes(prog_buf.getvalue())
    assert np.array_equal(prog, base)


def test_progressive_jpeg_truncated_raises():
    with pytest.raises(Exception):
        decode_jpeg_bytes(RGB_PROG[: len(RGB_PROG) // 2])


def _require_pillow_webp():
    pil = pytest.importorskip("PIL.Image")
    from PIL import features
    if not features.check("webp"):
        pytest.skip("Pillow 未启用 WebP")
    return pil


def test_webp_probe_and_decode_lossy_and_lossless():
    pil = _require_pillow_webp()
    src = pil.open(io.BytesIO(RGB_BASE)).convert("RGB")
    for lossless, expected_codec in [(False, "VP8"), (True, "VP8L")]:
        buf = io.BytesIO()
        src.save(buf, format="WEBP", lossless=lossless, quality=85)
        data = buf.getvalue()
        info = probe_webp_bytes(data)
        assert info["width"] == 16 and info["height"] == 16
        assert info["codec"] == expected_codec
        assert info["has_alpha"] is False
        got = decode_webp_bytes(data)
        with pil.open(io.BytesIO(data)) as ref_im:
            ref = np.array(ref_im.convert("RGB"), dtype=np.uint8)
        assert got.dtype == np.uint8 and got.shape == (16, 16, 3)
        assert np.array_equal(got, ref)


def test_webp_alpha_and_probe_pure_vp8x():
    pil = _require_pillow_webp()
    rgba = pil.open(io.BytesIO(RGB_BASE)).convert("RGB")
    alpha = pil.new("L", rgba.size)
    alpha.putdata([(i * 7) % 256 for i in range(rgba.size[0] * rgba.size[1])])
    rgba.putalpha(alpha)
    buf = io.BytesIO()
    rgba.save(buf, format="WEBP", lossless=True)
    data = buf.getvalue()
    info = probe_webp_bytes(data)
    assert info["has_alpha"] is True
    got = decode_webp_bytes(data)
    with pil.open(io.BytesIO(data)) as ref_im:
        ref = np.array(ref_im.convert("RGBA"), dtype=np.uint8)
    assert got.shape == (16, 16, 4)
    assert np.array_equal(got, ref)

    # 纯标准库 VP8X 容器解析（无像素 chunk 也可读画布尺寸与标志位）
    flags = bytes([0x10 | 0x02])
    payload = flags + b"\x00\x00\x00" + (2).to_bytes(3, "little") + (1).to_bytes(3, "little")
    vp8x = b"VP8X" + struct.pack("<I", len(payload)) + payload
    riff = b"RIFF" + struct.pack("<I", 4 + len(vp8x)) + b"WEBP" + vp8x
    meta = probe_webp_bytes(riff)
    assert meta["width"] == 3 and meta["height"] == 2
    assert meta["has_alpha"] is True and meta["animated"] is True
    status = webp_backend_status()
    assert status["riff_parser"] is True
    assert status["pure_numpy_vp8l_decoder"] is True
    assert status["pure_numpy_vp8_decoder"] is False
    assert status["pixel_decoder"] in ("numpy_vp8l", "numpy_vp8l+pillow")
    assert "VP8L" in status["supported_pixel_codecs"]


def test_webp_animated_frames():
    pil = _require_pillow_webp()
    f1 = pil.new("RGB", (8, 8), (255, 0, 0))
    f2 = pil.new("RGB", (8, 8), (0, 0, 255))
    buf = io.BytesIO()
    f1.save(buf, format="WEBP", save_all=True, append_images=[f2], duration=100, loop=0, lossless=True)
    data = buf.getvalue()
    info = probe_webp_bytes(data)
    assert info["animated"] is True
    frames, finfo = decode_webp_frames(data)
    assert len(frames) == 2 and finfo["frame_count"] == 2
    assert frames[0].shape == (8, 8, 3)
    assert int(frames[0][0, 0, 0]) > 200 and int(frames[1][0, 0, 2]) > 200
    first = decode_webp_bytes(data)
    assert np.array_equal(first, frames[0])


def test_webp_invalid_raises():
    with pytest.raises(ValueError):
        probe_webp_bytes(b"RIFF\x04\x00\x00\x00WEBP")
    with pytest.raises(ValueError):
        decode_webp_bytes(b"not a webp")


def test_mp4_mjpeg_demux_and_decode():
    mp4 = _make_mp4([RGB_BASE, RGB_PROG], codec=b"mjpa")
    info = inspect_mp4_bytes(mp4)
    assert info["major_brand"] == "isom"
    assert info["timescale"] == 1000 and info["duration_sec"] == pytest.approx(2.0)
    assert info["track_count"] == 1
    tr = info["tracks"][0]
    assert tr["handler"] == "vide" and tr["codec"] == "mjpa"
    assert (tr["width"], tr["height"]) == (16, 16)
    assert tr["sample_count"] == 2 and tr["keyframe_count"] == 2
    full = demux_mp4_bytes(mp4)
    assert full["tracks"][0]["samples"][0]["offset"] > 0
    frames = decode_mp4_frames(mp4)
    assert len(frames) == 2 and frames[0].shape == (16, 16, 3)
    assert np.array_equal(frames[0], decode_jpeg_bytes(RGB_BASE))
    assert np.array_equal(frames[1], decode_jpeg_bytes(RGB_PROG))
    assert np.array_equal(decode_mp4_first_frame(mp4), frames[0])
    assert len(decode_mp4_frames(mp4, max_frames=1)) == 1


def test_mp4_h264_metadata_only_and_explicit_error():
    mp4 = _make_mp4([b"\x00\x00\x00\x01\x67h264data", b"\x00\x00\x00\x01\x65frame"], codec=b"avc1")
    info = inspect_mp4_bytes(mp4)
    tr = info["tracks"][0]
    assert tr["codec"] == "avc1" and tr["sample_count"] == 2
    assert (tr["width"], tr["height"]) == (16, 16)
    with pytest.raises(ValueError, match="avc1|不内置"):
        decode_mp4_frames(mp4, backend="native")


def test_mp4_invalid_and_missing_moov():
    with pytest.raises(ValueError):
        inspect_mp4_bytes(b"not an mp4 file at all")
    ftyp_only = _box(b"ftyp", b"isom" + struct.pack(">I", 0) + b"isom")
    with pytest.raises(ValueError, match="moov"):
        demux_mp4_bytes(ftyp_only)


def test_load_image_supports_progressive_jpeg_and_webp(tmp_path):
    jpg = tmp_path / "prog.jpg"
    jpg.write_bytes(RGB_PROG)
    arr = load_image(str(jpg))
    assert arr.shape == (16, 16, 3)
    assert np.allclose(arr, decode_jpeg_bytes(RGB_PROG).astype(np.float64) / 255.0)

    pil = _require_pillow_webp()
    webp_path = tmp_path / "sample.webp"
    pil.open(io.BytesIO(RGB_BASE)).convert("RGB").save(str(webp_path), format="WEBP", lossless=True)
    arr2 = load_image(str(webp_path))
    assert arr2.shape == (16, 16, 3)
    assert np.allclose(arr2, decode_webp_bytes(webp_path.read_bytes()).astype(np.float64) / 255.0)


def test_video_backend_status_is_honest():
    status = video_backend_status()
    assert status["native_mp4_demux"] is True
    assert status["native_mjpeg_frames"] is True
    assert status["native_h264_h265_pixel_decode"] is False
    assert status["ffmpeg"] == ffmpeg_backend_status()
    if status["ffmpeg"]["available"]:
        assert status["compressed_video_decode"] == "ffmpeg"
        assert status["ffmpeg"]["path"]
        assert "ffmpeg" in status["ffmpeg"]["version"].lower()
    else:
        assert status["compressed_video_decode"] == "unavailable"
    with pytest.raises(ValueError):
        decode_mp4_frames(b"not mp4", backend="bogus")


def test_ffmpeg_h264_mp4_decode_end_to_end(tmp_path):
    status = video_backend_status()
    ff = status["ffmpeg"]
    if not ff["available"]:
        pytest.skip("当前环境没有可选 FFmpeg 后端（系统 ffmpeg / AMIKA_FFMPEG / imageio_ffmpeg）")
    w, h = 24, 16
    red = bytes([230, 20, 20])
    green = bytes([20, 220, 20])
    blue = bytes([20, 20, 230])
    raw = red * (w * h) + green * (w * h) + blue * (w * h)
    out_path = tmp_path / "h264.mp4"
    proc = subprocess.run(
        [ff["path"], "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{w}x{h}", "-r", "5", "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-frames:v", "3",
         str(out_path)],
        input=raw, capture_output=True, timeout=60, check=False,
    )
    if proc.returncode != 0:
        pytest.skip("FFmpeg 缺少 libx264 编码器: " + proc.stderr.decode("utf-8", "replace")[-300:])
    data = out_path.read_bytes()
    info = inspect_mp4_bytes(data)
    vt = info["tracks"][0]
    assert vt["codec"] in ("avc1", "avc3")
    assert vt["handler"] == "vide"
    assert vt["width"] == w
    assert vt["height"] == h

    frames = decode_mp4_frames(data, backend="auto")
    assert len(frames) == 3
    assert all(f.shape == (h, w, 3) and f.dtype == np.uint8 for f in frames)
    means = [f.reshape(-1, 3).mean(axis=0) for f in frames]
    assert means[0][0] > 150 and means[1][1] > 140 and means[2][2] > 150

    two = decode_mp4_frames(data, backend="ffmpeg", max_frames=2)
    assert len(two) == 2
    assert np.array_equal(two[0], frames[0])
    first = decode_mp4_first_frame(data, backend="ffmpeg")
    assert first.shape == (h, w, 3)
    assert np.array_equal(first, frames[0])
    assert decode_mp4_frames(data, backend="ffmpeg", max_frames=0) == []


def test_h264_without_ffmpeg_reports_clear_error(monkeypatch):
    import amika_ng.selfmodel.video as video_mod

    monkeypatch.setattr(video_mod, "ffmpeg_backend_status", lambda: {
        "available": False, "path": "", "source": "", "version": "", "searched": [],
    })
    payload = b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00isom" + b"\x01\x02\x03\x04"
    mp4 = _make_mp4([payload], codec=b"avc1")
    with pytest.raises(ValueError, match="FFmpeg|不内置"):
        video_mod.decode_mp4_frames(mp4, backend="auto")
    with pytest.raises(ValueError, match="FFmpeg"):
        video_mod.decode_mp4_frames(mp4, backend="ffmpeg")
    with pytest.raises(ValueError, match="avc1|不内置"):
        video_mod.decode_mp4_frames(mp4, backend="native")


def _block_pillow_imports(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("Pillow 被测试禁用")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_webp_vp8l_pure_numpy_static_without_pillow(monkeypatch):
    pil = _require_pillow_webp()
    rng = np.random.RandomState(2026)
    cases = []
    cases.append(("rgb", rng.randint(0, 256, (31, 19, 3), dtype=np.uint8)))
    cases.append(("rgba", rng.randint(0, 256, (23, 17, 4), dtype=np.uint8)))
    grad = np.zeros((20, 20, 4), dtype=np.uint8)
    grad[..., 0] = (np.arange(20)[None, :] * 11) % 256
    grad[..., 1] = (np.arange(20)[:, None] * 9) % 256
    grad[..., 2] = 77
    grad[..., 3] = (255 - np.arange(20)[None, :] * 10) % 256
    cases.append(("gradient_rgba", grad))
    pal = rng.randint(0, 8, (21, 13, 4), dtype=np.uint8) * 31
    cases.append(("palette8_rgba", pal))

    prepared = []
    for name, arr in cases:
        mode = "RGBA" if arr.shape[2] == 4 else "RGB"
        buf = io.BytesIO()
        pil.fromarray(arr, mode=mode).save(buf, format="WEBP", lossless=True)
        data = buf.getvalue()
        info = probe_webp_bytes(data)
        assert info["codec"] == "VP8L", name
        with pil.open(io.BytesIO(data)) as ref_im:
            ref = np.array(ref_im.convert(mode), dtype=np.uint8)
        prepared.append((name, data, ref, mode))

    # 在解码阶段彻底禁用 Pillow，证明静态 VP8L 走纯 NumPy 自研路径
    _block_pillow_imports(monkeypatch)
    for name, data, ref, mode in prepared:
        got = decode_webp_bytes(data)
        assert got.dtype == np.uint8 and got.shape == ref.shape, name
        assert np.array_equal(got, ref), name
    frames, finfo = decode_webp_frames(prepared[0][1])
    assert len(frames) == 1 and finfo["pixel_backend"] == "numpy_vp8l"
    assert np.array_equal(frames[0], prepared[0][2])


def test_webp_vp8l_pure_numpy_animation_without_pillow(monkeypatch):
    pil = _require_pillow_webp()

    def make_anim(frames, mode, durations):
        ims = [pil.fromarray(f, mode=mode) for f in frames]
        buf = io.BytesIO()
        ims[0].save(buf, format="WEBP", save_all=True, append_images=ims[1:],
                    duration=durations, loop=2, lossless=True)
        data = buf.getvalue()
        ref = []
        with pil.open(io.BytesIO(data)) as rim:
            for i in range(len(frames)):
                rim.seek(i)
                rim.load()
                ref.append(np.array(rim.convert(mode), dtype=np.uint8))
        return data, ref

    # 不透明 RGB 动画：三帧纯色
    rgb_frames = []
    for color in [(255, 0, 0), (0, 0, 255), (0, 220, 0)]:
        f = np.zeros((8, 8, 3), dtype=np.uint8)
        f[:] = color
        rgb_frames.append(f)
    rgb_data, rgb_ref = make_anim(rgb_frames, "RGB", [100, 150, 200])

    # 带 alpha 的局部矩形动画
    f1 = np.zeros((10, 10, 4), dtype=np.uint8)
    f1[2:8, 2:8] = (255, 0, 0, 255)
    f2 = np.zeros((10, 10, 4), dtype=np.uint8)
    f2[0:5, 0:5] = (0, 255, 0, 128)
    f3 = np.zeros((10, 10, 4), dtype=np.uint8)
    f3[4:10, 4:10] = (0, 0, 255, 255)
    alpha_data, alpha_ref = make_anim([f1, f2, f3], "RGBA", [50, 60, 70])

    _block_pillow_imports(monkeypatch)
    for data, ref, durations in [(rgb_data, rgb_ref, [100, 150, 200]),
                                 (alpha_data, alpha_ref, [50, 60, 70])]:
        frames, info = decode_webp_frames(data)
        assert info["pixel_backend"] == "numpy_vp8l_animation"
        assert info["frame_count"] == len(ref) == 3
        assert info["durations"] == durations
        assert info["loop_count"] == 2
        for i, (got, expected) in enumerate(zip(frames, ref)):
            assert got.shape == expected.shape, i
            assert np.array_equal(got, expected), i


def test_webp_lossy_without_pillow_reports_clear_error(monkeypatch):
    pil = _require_pillow_webp()
    src = pil.open(io.BytesIO(RGB_BASE)).convert("RGB")
    buf = io.BytesIO()
    src.save(buf, format="WEBP", lossless=False, quality=85)
    data = buf.getvalue()
    assert probe_webp_bytes(data)["codec"] == "VP8"
    _block_pillow_imports(monkeypatch)
    with pytest.raises(ValueError, match="Pillow|VP8"):
        decode_webp_bytes(data)


def test_vp8l_invalid_payload_raises():
    with pytest.raises(ValueError):
        decode_vp8l_payload(b"\x2f\x00")
    with pytest.raises(ValueError, match="签名"):
        decode_vp8l_payload(b"\x00" * 10)
    with pytest.raises(ValueError, match="version"):
        decode_vp8l_payload(b"\x2f" + (7 << 29).to_bytes(4, "little"))


def _spec_alpha_reference(residual, width, height, filt):
    """按 RFC 9649 图 11 逐像素独立计算逆 alpha 滤波结果。"""
    out = [[0] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            if filt == 0:
                pred = 0
            elif x == 0 and y == 0:
                pred = 0
            elif filt in (1, 3) and x == 0:
                pred = out[y - 1][0]
            elif filt in (2, 3) and y == 0:
                pred = out[y][x - 1]
            elif filt == 1:
                pred = out[y][x - 1]
            elif filt == 2:
                pred = out[y - 1][x]
            else:
                a = out[y][x - 1]
                b = out[y - 1][x]
                c = out[y - 1][x - 1]
                pred = max(0, min(255, a + b - c))
            out[y][x] = (pred + int(residual[y][x])) & 0xFF
    return np.array(out, dtype=np.uint8)


def test_alph_raw_filters_match_spec_independent_reference():
    rng = np.random.RandomState(7)
    width, height = 13, 9
    for filt in range(4):
        residual = rng.randint(0, 256, (height, width), dtype=np.uint8)
        payload = bytes([filt << 2]) + residual.tobytes()
        got = decode_webp_alpha(payload, width, height)
        ref = _spec_alpha_reference(residual, width, height, filt)
        assert got.dtype == np.uint8 and got.shape == (height, width)
        assert np.array_equal(got, ref), filt
        hdr = parse_alph_header(filt << 2)
        assert hdr["compression_method"] == 0 and hdr["compression"] == "raw"
        assert hdr["filter_method"] == filt
        assert hdr["preprocessing"] == 0 and hdr["reserved"] == 0


def test_alph_pure_numpy_matches_pillow_for_raw_filtered_and_vp8l_variants(monkeypatch):
    pil = _require_pillow_webp()
    rng = np.random.RandomState(2027)
    h, w = 24, 32

    def solid():
        return np.full((h, w, 4), 100, dtype=np.uint8)

    raw = solid()
    raw[..., 3] = rng.randint(0, 256, (h, w), dtype=np.uint8)
    horiz = solid()
    horiz[..., 3] = ((90 + np.arange(h)[:, None] * 10 + np.arange(w)[None, :] * 3) % 256).astype(np.uint8)
    vertical = solid()
    vertical[..., 3] = ((60 + np.arange(w)[None, :] * 7) % 256).astype(np.uint8)
    block = solid()
    block[..., 3] = np.where(np.arange(h)[:, None] < h // 2, 200, 50) * np.ones((1, w), dtype=np.uint8)
    cases = [("raw", raw), ("horizontal", horiz), ("vertical", vertical), ("block", block)]

    prepared = []
    for name, arr in cases:
        buf = io.BytesIO()
        pil.fromarray(arr, "RGBA").save(buf, format="WEBP", lossless=False, quality=80, method=6)
        data = buf.getvalue()
        ch = {fc: data[s:e] for fc, s, e in _webp_chunks(data)}
        assert b"ALPH" in ch and b"VP8 " in ch, name
        with pil.open(io.BytesIO(data)) as im:
            ref_rgba = np.array(im.convert("RGBA"), dtype=np.uint8)
        prepared.append((name, data, ch[b"ALPH"], ch[b"VP8 "], ref_rgba))

    # 独立解码 alpha 平面不导入 Pillow
    _block_pillow_imports(monkeypatch)
    for name, data, alph, vp8, ref_rgba in prepared:
        got_alpha = decode_webp_alpha(alph, w, h)
        assert np.array_equal(got_alpha, ref_rgba[:, :, 3]), name
        info = inspect_vp8_bytes(vp8)
        assert info["frame_type"] == "keyframe"
        assert info["version"] == 0 and info["show_frame"] is True
        assert info["width"] == w and info["height"] == h
        assert info["first_part_size"] > 0
        assert probe_webp_bytes(data)["codec"] == "VP8"
        # 没有 Pillow 时颜色像素仍诚实报错，并说明 alpha 可由自研解码
        with pytest.raises(ValueError, match="ALPH|decode_webp_alpha"):
            decode_webp_bytes(data)


def test_decode_webp_bytes_uses_pure_numpy_alpha_with_pillow():
    pil = _require_pillow_webp()
    h, w = 22, 30
    arr = np.full((h, w, 4), 180, dtype=np.uint8)
    arr[..., 3] = ((30 + np.arange(h)[:, None] * 9 + np.arange(w)[None, :] * 4) % 256).astype(np.uint8)
    buf = io.BytesIO()
    pil.fromarray(arr, "RGBA").save(buf, format="WEBP", lossless=False, quality=75, method=6)
    data = buf.getvalue()
    ch = {fc: data[s:e] for fc, s, e in _webp_chunks(data)}
    pure_alpha = decode_webp_alpha(ch[b"ALPH"], w, h)
    got = decode_webp_bytes(data)
    assert got.shape == (h, w, 4) and got.dtype == np.uint8
    assert np.array_equal(got[:, :, 3], pure_alpha)
    with pil.open(io.BytesIO(data)) as im:
        ref = np.array(im.convert("RGBA"), dtype=np.uint8)
    assert np.array_equal(got, ref)
    frames, info = decode_webp_frames(data)
    assert len(frames) == 1 and np.array_equal(frames[0], ref)
    assert info["pixel_backend"] == "numpy_alph+pillow_vp8"


def test_webp_mixed_lossy_animation_composited_with_pure_alpha_and_blend():
    pil = _require_pillow_webp()
    f1 = np.zeros((12, 12, 4), dtype=np.uint8)
    f1[2:10, 2:10] = (255, 0, 0, 255)
    f2 = np.zeros((12, 12, 4), dtype=np.uint8)
    f2[0:7, 0:7] = (0, 255, 0, 128)
    f3 = np.zeros((12, 12, 4), dtype=np.uint8)
    f3[5:12, 5:12] = (0, 0, 255, 200)
    ims = [pil.fromarray(f, "RGBA") for f in (f1, f2, f3)]
    buf = io.BytesIO()
    ims[0].save(buf, format="WEBP", save_all=True, append_images=ims[1:],
                duration=[50, 60, 70], loop=2, lossless=False, quality=80, method=4)
    data = buf.getvalue()
    assert probe_webp_bytes(data)["animated"] is True
    frames, info = decode_webp_frames(data)
    assert info["pixel_backend"] == "numpy_alph+pillow_vp8_animation"
    assert info["durations"] == [50, 60, 70]
    assert info["loop_count"] == 2
    assert info["frame_count"] == 3
    with pil.open(io.BytesIO(data)) as im:
        for i in range(im.n_frames):
            im.seek(i)
            im.load()
            ref = np.array(im.convert("RGBA"), dtype=np.uint8)
            assert frames[i].shape == ref.shape, i
            assert np.array_equal(frames[i], ref), i


def test_parse_alph_header_and_invalid_alph_vp8_inputs():
    hdr = parse_alph_header((1 << 0) | (1 << 2) | (1 << 4) | (1 << 6))
    assert hdr == {
        "compression_method": 1, "compression": "vp8l",
        "filter_method": 1, "filter": "horizontal",
        "preprocessing": 1, "reserved": 1,
    }
    # 原始模式长度不足
    with pytest.raises(ValueError, match="长度不足"):
        decode_webp_alpha(bytes([0]) + b"\x00" * 5, 4, 4)
    # 保留的压缩方式
    with pytest.raises(ValueError, match="compression_method"):
        decode_webp_alpha(bytes([2]) + b"\x00" * 16, 4, 4)
    with pytest.raises(ValueError, match="画布尺寸"):
        decode_webp_alpha(bytes([0]), 0, 4)
    with pytest.raises(ValueError, match="为空"):
        decode_webp_alpha(b"", 4, 4)
    assert parse_alph_header(2)["compression"] == "reserved"
    with pytest.raises(ValueError, match="过短"):
        inspect_vp8_bytes(b"\x00" * 5)
    with pytest.raises(ValueError, match="起始码"):
        inspect_vp8_bytes(b"\x00\x00\x00" + b"bad!" + b"\x00" * 8)
    # 非关键帧只解析帧标签
    inter = inspect_vp8_bytes(bytes([0x01, 0x00, 0x00]) + b"\x00" * 10)
    assert inter["frame_type"] == "interframe" and "width" not in inter
    status = webp_backend_status()
    assert status["pure_numpy_alph_decoder"] is True
    assert status["supported_alpha_chunk"] == "raw+vp8l_image_stream"
    assert status["pure_numpy_vp8_decoder"] is False


def test_vp8l_encoder_roundtrip_without_pillow_and_load_image(monkeypatch, tmp_path):
    rng = np.random.RandomState(2031)
    rgb = rng.randint(0, 256, (9, 13, 3), dtype=np.uint8)
    rgba = rng.randint(0, 256, (7, 11, 4), dtype=np.uint8)
    gray = rng.randint(0, 256, (6, 8), dtype=np.uint8)
    opaque4 = np.dstack([
        rng.randint(0, 256, (5, 5, 3), dtype=np.uint8),
        np.full((5, 5), 255, dtype=np.uint8),
    ])
    float01 = rng.rand(4, 5, 3).astype(np.float32)
    cases = [
        ("rgb", rgb, False),
        ("rgba", rgba, True),
        ("gray", gray, False),
        ("opaque4", opaque4, False),
        ("float01", (float01 * 255.0 + 0.5).astype(np.uint8), False),
    ]

    # 先编码（编码器是纯 NumPy，不触发 Pillow）
    encoded = []
    for name, arr, has_alpha in cases:
        if arr.dtype != np.uint8:
            rgba_expected = np.concatenate(
                [arr, np.full(arr.shape[:2] + (1,), 255, np.uint8)], axis=2)
        elif arr.ndim == 2:
            rgba_expected = np.concatenate(
                [np.repeat(arr[:, :, None], 3, axis=2),
                 np.full(arr.shape + (1,), 255, np.uint8)], axis=2)
        elif arr.shape[2] == 3:
            rgba_expected = np.concatenate(
                [arr, np.full(arr.shape[:2] + (1,), 255, np.uint8)], axis=2)
        else:
            rgba_expected = arr
        payload = encode_vp8l_payload(arr)
        assert payload[0] == 0x2F
        data = encode_webp_lossless_bytes(arr)
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        assert data[12:16] == b"VP8L"
        encoded.append((name, data, rgba_expected, has_alpha))

    # 禁用 Pillow 后完成解码与文件加载，证明编解码均不依赖 PIL
    _block_pillow_imports(monkeypatch)
    for name, data, rgba_expected, has_alpha in encoded:
        info = probe_webp_bytes(data)
        assert info["codec"] == "VP8L", name
        assert info["has_alpha"] is has_alpha, name
        assert info["width"] == rgba_expected.shape[1]
        assert info["height"] == rgba_expected.shape[0]
        got = decode_webp_bytes(data)
        if has_alpha:
            assert got.shape == rgba_expected.shape and np.array_equal(got, rgba_expected), name
        else:
            assert got.shape == rgba_expected[:, :, :3].shape
            assert np.array_equal(got, rgba_expected[:, :, :3]), name
        frames, finfo = decode_webp_frames(data)
        assert len(frames) == 1 and finfo["pixel_backend"] == "numpy_vp8l"
        assert np.array_equal(frames[0], got), name

    out = tmp_path / "roundtrip.webp"
    save_webp_lossless(str(out), rgba)
    assert out.read_bytes() == encoded[1][1]
    loaded = load_image(str(out), channels=4, normalize=False)
    assert loaded.shape == rgba.shape
    assert np.array_equal(loaded.astype(np.uint8), rgba)
    loaded_rgb = load_image(str(out), channels=3, normalize=False)
    assert np.array_equal(loaded_rgb.astype(np.uint8), rgba[:, :, :3])


def test_vp8l_encoder_output_accepted_by_pillow_pixel_exact():
    pil = _require_pillow_webp()
    rng = np.random.RandomState(2032)
    for arr, mode in [
        (rng.randint(0, 256, (10, 14, 3), dtype=np.uint8), "RGB"),
        (rng.randint(0, 256, (8, 12, 4), dtype=np.uint8), "RGBA"),
    ]:
        data = encode_webp_lossless_bytes(arr)
        with pil.open(io.BytesIO(data)) as im:
            im.load()
            assert im.size == (arr.shape[1], arr.shape[0])
            assert im.mode == mode
            ref = np.array(im.convert(mode), dtype=np.uint8)
        assert np.array_equal(ref, arr)
        assert np.array_equal(decode_webp_bytes(data), arr)


def test_vp8l_encoder_invalid_inputs_and_status():
    with pytest.raises(ValueError, match="形状无效"):
        encode_vp8l_payload(np.zeros((4, 4, 2), dtype=np.uint8))
    with pytest.raises(ValueError, match="形状无效"):
        encode_vp8l_payload(np.zeros((4,), dtype=np.uint8))
    with pytest.raises(ValueError, match="尺寸为空"):
        encode_vp8l_payload(np.zeros((0, 4, 3), dtype=np.uint8))
    # 浮点输入 0..1 自动放大到 0..255
    f = np.zeros((2, 2, 3), dtype=np.float32)
    f[0, 0] = (1.0, 0.5, 0.0)
    got = decode_vp8l_payload(encode_vp8l_payload(f))
    assert got[0, 0].tolist() == [255, 128, 0, 255]
    status = webp_backend_status()
    assert status["pure_numpy_vp8l_encoder"] is True
    assert status["vp8l_encoder_mode"] == "literal8_subtract_green"
    assert status["pure_numpy_vp8l_animation_encoder"] is True


def test_webp_lossless_animation_encoder_roundtrip_without_pillow(monkeypatch, tmp_path):
    rng = np.random.RandomState(2033)
    frames = []
    for color in [(255, 0, 0, 255), (0, 200, 0, 128), (0, 0, 255, 60)]:
        f = np.zeros((10, 12, 4), dtype=np.uint8)
        f[2:8, 2:9] = color
        frames.append(f)
    frames.append(rng.randint(0, 256, (10, 12, 4), dtype=np.uint8))
    data = encode_webp_animation_bytes(
        frames, durations=[50, 60, 70, 80], loop_count=3, background=(10, 20, 30, 255))
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    # 先确认容器结构为自研预期：VP8X + ANIM + 4×ANMF，无 ALPH/VP8
    _block_pillow_imports(monkeypatch)
    info = probe_webp_bytes(data)
    assert info["animated"] is True and info["has_alpha"] is True
    assert info["width"] == 12 and info["height"] == 10
    assert info["chunks"] == ["VP8X", "ANIM", "ANMF", "ANMF", "ANMF", "ANMF"]

    got, dinfo = decode_webp_frames(data)
    assert dinfo["pixel_backend"] == "numpy_vp8l_animation"
    assert dinfo["durations"] == [50, 60, 70, 80]
    assert dinfo["loop_count"] == 3
    assert dinfo["frame_count"] == 4
    for i, (g, f) in enumerate(zip(got, frames)):
        assert g.shape == f.shape and np.array_equal(g, f), i

    out = tmp_path / "anim.webp"
    save_webp_animation(str(out), frames, durations=[50, 60, 70, 80],
                        loop_count=3, background=(10, 20, 30, 255))
    assert out.read_bytes() == data


def test_webp_lossless_animation_encoder_opaque_and_empty_alpha_flags():
    f1 = np.full((6, 8, 3), 180, dtype=np.uint8)
    f2 = np.zeros((6, 8, 3), dtype=np.uint8)
    f2[1:4, 2:6] = (20, 40, 60)
    data = encode_webp_animation_bytes([f1, f2])  # 默认 100ms、无限循环、透明背景
    info = probe_webp_bytes(data)
    assert info["animated"] is True
    assert info["has_alpha"] is False
    got, dinfo = decode_webp_frames(data)
    # 帧本身不透明，但 ANIM 背景透明 → has_alpha 由 VP8X 标记决定；这里验证像素还原
    assert dinfo["durations"] == [100, 100] and dinfo["loop_count"] == 0
    assert len(got) == 2
    assert np.array_equal(got[0][:, :, :3], f1)
    assert np.array_equal(got[1][:, :, :3], f2)


def test_webp_lossless_animation_encoder_output_accepted_by_pillow():
    pil = _require_pillow_webp()
    rng = np.random.RandomState(2034)
    frames = []
    for i in range(3):
        f = np.zeros((9, 11, 4), dtype=np.uint8)
        f[1 + i:6 + i, 2:9] = (255 - i * 40, 30 * i, 120, 255 - 70 * i)
        f[0, 0] = rng.randint(0, 256, 4, dtype=np.uint8)
        frames.append(f)
    data = encode_webp_animation_bytes(frames, durations=[40, 50, 60], loop_count=2)
    with pil.open(io.BytesIO(data)) as im:
        assert im.n_frames == 3 and im.info.get("loop") == 2
        for i, f in enumerate(frames):
            im.seek(i)
            im.load()
            ref = np.array(im.convert("RGBA"), dtype=np.uint8)
            assert np.array_equal(ref, f), i


def test_webp_animation_encoder_invalid_args():
    f = np.zeros((4, 4, 4), dtype=np.uint8)
    f2 = np.zeros((4, 5, 4), dtype=np.uint8)
    with pytest.raises(ValueError, match="至少需要 1 帧"):
        encode_webp_animation_bytes([])
    with pytest.raises(ValueError, match="尺寸"):
        encode_webp_animation_bytes([f, f2])
    with pytest.raises(ValueError, match="durations"):
        encode_webp_animation_bytes([f, f], durations=[10])
    with pytest.raises(ValueError, match="uint24"):
        encode_webp_animation_bytes([f], durations=[0x1000000])
    with pytest.raises(ValueError, match="uint16"):
        encode_webp_animation_bytes([f], loop_count=70000)
    with pytest.raises(ValueError, match="background"):
        encode_webp_animation_bytes([f], background=(1, 2, 3))
    with pytest.raises(ValueError, match="background"):
        encode_webp_animation_bytes([f], background=(1, 2, 3, 300))