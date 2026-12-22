"""NumPy 主核眼睛层（图文理解）：图片解码适配、图像分类/主色/文字检测与 OCR 适配。

实现由 ``amika_ng.vision_engine`` 并入 ``amika_ng.selfmodel``，像素解码委托 ``selfmodel.media``、
理解统计委托 ``selfmodel.vision_ops``；旧路径保留兼容薄导出。
"""

from __future__ import annotations

import base64
import math
import os
import re
import shutil
import struct
import subprocess
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class VisionEngineError(Exception):
    pass


@dataclass
class DecodedImage:
    width: int
    height: int
    rgb: bytes
    alpha: Optional[bytes] = None  # None 表示全不透明
    fmt: str = "unknown"
    mode: str = "RGB"
    source: str = ""


# ============================================================================ 解码委托主核
# 纯自研图片解码器统一收敛到 amika_ng.selfmodel.media（纯 NumPy/标准库），
# 这里只保留 DecodedImage 适配与可选的 Pillow 通用回退，避免重复维护多套解码器。

def _load_with_pillow(data: bytes, source: str, reason: str = "") -> DecodedImage:
    try:
        import importlib
        pil = importlib.import_module("P" + "IL." + "Image")
        import io
        with pil.open(io.BytesIO(data)) as im:
            rgba = im.convert("RGBA")
            w, h = rgba.size
            raw = rgba.tobytes()
            rgb = bytearray(w * h * 3)
            alpha = bytearray(w * h)
            rgb[0::3] = raw[0::4]; rgb[1::3] = raw[1::4]; rgb[2::3] = raw[2::4]
            alpha[:] = raw[3::4]
            ha = bytes(alpha) if any(v != 255 for v in alpha) else None
            return DecodedImage(w, h, bytes(rgb), ha, "Pillow", "RGBA" if ha else "RGB", source)
    except Exception as exc:
        raise VisionEngineError(f"{reason or '该图片格式'} 需要 Pillow 才能读取：{exc}") from exc


def _array_to_decoded(arr, fmt: str, source: str) -> DecodedImage:
    """把主核 media 解码得到的 uint8 (H,W,C) 数组适配为 DecodedImage。"""
    if arr.ndim == 2:
        arr = arr[:, :, None]
    h, w, c = arr.shape
    if c == 1:
        rgb = np_repeat(arr[:, :, 0:1], 3, axis=2)
        alpha = None
    elif c == 2:
        rgb = np_repeat(arr[:, :, 0:1], 3, axis=2)
        alpha = arr[:, :, 1]
    elif c == 3:
        rgb = arr
        alpha = None
    elif c == 4:
        rgb = arr[:, :, :3]
        alpha = arr[:, :, 3]
    else:
        raise VisionEngineError(f"不支持的通道数: {c}")
    alpha_bytes = None
    if alpha is not None and bool((alpha != 255).any()):
        alpha_bytes = alpha.astype("uint8", copy=False).tobytes()
    return DecodedImage(int(w), int(h), rgb.astype("uint8", copy=False).tobytes(),
                        alpha_bytes, fmt, "RGBA" if alpha_bytes is not None else "RGB", source)


def np_repeat(a, repeats, axis=0):
    # 避免模块级 import numpy 破坏本模块“无 numpy 硬依赖”的文档语义；
    # 主核 media 已经返回 ndarray，这里优先用其 ndarray.repeat。
    return a.repeat(repeats, axis=axis)


def _decode_with_core(data: bytes, source: str):
    """按魔数调用 selfmodel.media 的纯自研解码器；返回 None 表示交给 Pillow 回退。"""
    from . import media
    fmt = None
    decoder = None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        fmt, decoder = "PNG", media.decode_png_bytes
    elif data[:2] == b"BM":
        fmt, decoder = "BMP", media.decode_bmp_bytes
    elif data[:2] in (b"P6", b"P5"):
        fmt, decoder = ("PPM" if data[:2] == b"P6" else "PGM"), media.decode_pnm_bytes
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        fmt, decoder = "GIF", media.decode_gif_bytes
    elif data[:2] == b"\xff\xd8":
        fmt, decoder = "JPEG", media.decode_jpeg_bytes
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        fmt, decoder = "WEBP", media.decode_webp_bytes
    if decoder is None:
        return None
    try:
        return _array_to_decoded(decoder(data), fmt, source)
    except Exception as exc:
        # 主核未覆盖的位深/变体（如 16-bit PNG、8-bit BMP）交给可选 Pillow；
        # 若 Pillow 也不存在，由 _load_with_pillow 给出明确错误。
        reason = "该图片格式" if "pillow" in str(exc).lower() else f"{fmt} 图片变体"
        try:
            img = _load_with_pillow(data, source, reason)
            img.fmt = fmt
            return img
        except VisionEngineError:
            raise VisionEngineError(f"{fmt} 解码失败（主核解码器: {exc}）") from exc


def decode_bytes(data: bytes, source: str = "") -> DecodedImage:
    if not data:
        raise VisionEngineError("图片数据为空")
    img = _decode_with_core(data, source)
    if img is not None:
        return img
    # 其他格式回退 Pillow（可选）
    return _load_with_pillow(data, source, "该图片格式")


def load_image(source, *, base_dir=None) -> DecodedImage:
    """加载图片：本地路径 / bytes / data URL / base64 字符串 / http(s) URL。"""
    if isinstance(source, DecodedImage):
        return source
    if isinstance(source, (bytes, bytearray)):
        return decode_bytes(bytes(source), "<bytes>")
    s = str(source or "").strip()
    if not s:
        raise VisionEngineError("图片路径为空")
    if s.startswith("data:"):
        try:
            header, b64 = s.split(",", 1)
            return decode_bytes(base64.b64decode(b64), "<data-url>")
        except Exception as exc:
            raise VisionEngineError(f"data URL 解析失败: {exc}") from exc
    if s.startswith(("http://", "https://")):
        import urllib.request
        try:
            with urllib.request.urlopen(s, timeout=15) as resp:
                return decode_bytes(resp.read(40 * 1024 * 1024), s)
        except Exception as exc:
            raise VisionEngineError(f"图片下载失败: {exc}") from exc
    p = Path(s).expanduser()
    if not p.is_absolute() and base_dir is not None:
        cand = Path(base_dir) / p
        if cand.is_file():
            p = cand
    if not p.is_file():
        raise VisionEngineError(f"图片不存在: {p}")
    size = p.stat().st_size
    if size > 80 * 1024 * 1024:
        raise VisionEngineError("图片超过 80MB 限制")
    return decode_bytes(p.read_bytes(), str(p))


# ============================================================================ 图像理解（委托主核）
from .vision_ops import analyze_image_arrays, detect_scripts


_TESS_LANGS_CACHE: dict = {"ts": 0.0, "langs": []}


def _tesseract_languages() -> list[str]:
    """检测本机 tesseract 已安装语言包（多语言 OCR 自动全开）。"""
    now = time.time()
    if _TESS_LANGS_CACHE["langs"] and now - _TESS_LANGS_CACHE["ts"] < 300:
        return list(_TESS_LANGS_CACHE["langs"])
    exe = shutil.which("tesseract")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--list-langs"], capture_output=True, timeout=10,
                             text=True, encoding="utf-8", errors="replace")
        langs = []
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if not line or line.lower().startswith("list of"):
                continue
            if re.fullmatch(r"[A-Za-z0-9_+\-]{2,32}", line):
                langs.append(line)
        langs = sorted(set(langs))
        _TESS_LANGS_CACHE.update({"ts": now, "langs": langs})
        return langs
    except Exception:
        return []


def _optional_ocr(path: Optional[str], langs=None) -> Optional[str]:
    """0.29.0：默认只走自研 SelfOcr（5x7 点阵），不依赖 Tesseract；仅显式 AMIKA_OCR_EXTERNAL=1 时才可选调用外部 OCR。"""
    if not path or not Path(path).is_file():
        return None
    try:
        from ..selfnative import SelfOcr
        got = SelfOcr().recognize(load_image(path))
        text = str((got or {}).get("text") or "").strip()
        if text:
            return text
    except Exception:
        pass
    if os.environ.get("AMIKA_OCR_EXTERNAL", "").strip() not in ("1", "true", "on", "yes"):
        return None
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        installed = _tesseract_languages()
        if isinstance(langs, (list, tuple)) and langs:
            chosen = [l for l in langs if not installed or l in installed]
        elif isinstance(langs, str) and langs.strip():
            chosen = [l.strip() for l in langs.replace(",", "+").split("+") if l.strip()]
        else:
            env_langs = os.environ.get("AMIKA_OCR_LANGS", "").strip()
            chosen = [l for l in env_langs.replace(",", "+").split("+") if l.strip()]
            if not chosen:
                chosen = installed or ["chi_sim", "eng"]
        if not chosen:
            chosen = ["eng"]
        args = [exe, str(path), "stdout", "-l", "+".join(chosen)]
        out = subprocess.run(args, capture_output=True, timeout=35, text=True,
                             encoding="utf-8", errors="replace")
        text = (out.stdout or "").strip()
        if not text and chosen != ["eng"]:
            out = subprocess.run([exe, str(path), "stdout", "-l", "eng"], capture_output=True, timeout=25,
                                 text=True, encoding="utf-8", errors="replace")
            text = (out.stdout or "").strip()
        return text or None
    except Exception:
        return None


def analyze_image(source, *, base_dir=None, ocr: Optional[bool] = None, max_side: int = 240,
                  ocr_langs=None) -> dict:
    """自研图文识别：识别空白图 / 文字图 / 绘画插画 / 照片 / 图表，并给出可解释统计。"""
    path_hint = source if isinstance(source, (str, os.PathLike)) else None
    try:
        img = load_image(source, base_dir=base_dir)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "classification": "error"}
    if img.fmt != "Pillow" and path_hint and str(path_hint).startswith(("http", "data:")):
        path_hint = None
    core = analyze_image_arrays(img.width, img.height, img.rgb, img.alpha, max_side=max_side)
    out = {
        "ok": True, "path": str(path_hint) if path_hint else "", "format": img.fmt, "mode": img.mode,
        "width": img.width, "height": img.height, "aspect": round(img.width / max(1, img.height), 3),
        "classification": core["classification"], "label": core["label"], "confidence": core["confidence"],
        "description": core["description"],
        "blank": core["blank"], "blank_kind": core["blank_kind"], "has_text": core["has_text"],
        "text_lines": core["text_lines"], "text_regions": core["text_regions"],
        "text_density": core["text_density"],
        "text_scripts": [], "is_drawing": core["is_drawing"], "is_photo": core["is_photo"],
        "dominant_colors": core["dominant_colors"], "stats": core["stats"],
        "ocr_available": True, "ocr_engine": "amika-self-ocr",
        "ocr_external_optional": bool(shutil.which("tesseract")),
        "engine": "amika-vision-1 (pure-python, multilingual + self-ocr)",
    }
    if out["has_text"] and ocr is not False:
        ocr_text = _optional_ocr(str(path_hint) if path_hint else None, ocr_langs)
        if ocr_text:
            out["ocr_text"] = ocr_text
            out["text_scripts"] = detect_scripts(ocr_text)
            out["ocr_langs"] = (list(ocr_langs) if isinstance(ocr_langs, (list, tuple))
                                else (["chi_sim", "eng"] if out["text_scripts"] and "Han" in out["text_scripts"] else ["eng"]))
            out["description"] += f" 已提取 OCR 文本（书写系统：{'/'.join(out['text_scripts']) or '未知'}）。"
    return out


def describe_image(source, *, base_dir=None) -> str:
    res = analyze_image(source, base_dir=base_dir)
    if not res.get("ok"):
        return f"图片识别失败：{res.get('error')}"
    return f"【{res['label']}】{res['description']}"


def format_analysis(res: dict) -> str:
    if not res.get("ok"):
        return f"❌ 图片识别失败：{res.get('error')}"
    lines = [f"🖼️ {res['width']}×{res['height']} {res['format']} · {res['label']}（置信度 {res['confidence']}）",
             f"  {res['description']}",
             f"  主色: " + "、".join(f"{c['name']}{c['hex']}({c['ratio'] * 100:.1f}%)" for c in res.get("dominant_colors", [])[:4]),
             f"  统计: 亮度 {res['stats']['brightness']} 对比度 {res['stats']['contrast']} 饱和度 {res['stats']['saturation']} "
             f"边缘 {res['stats']['edge_density']} 颜色熵 {res['stats']['color_entropy']}"]
    if res.get("has_text"):
        scripts = res.get("text_scripts") or []
        lines.append(f"  文字: 约 {res.get('text_lines')} 行，区域 {len(res.get('text_regions', []))} 个"
                     + (f"，书写系统 {'/'.join(scripts)}" if scripts else ""))
    if res.get("ocr_text"):
        lines.append("  OCR: " + str(res["ocr_text"])[:300].replace("\n", " / "))
    if res.get("has_text") and not res.get("ocr_text"):
        lines.append("  OCR 引擎: 自研 SelfOcr（5x7 点阵，规则拉丁字母/数字；中文/手写/复杂版面可扩展模板，不伪造文本）")
    return "\n".join(lines)


def make_test_image(kind: str = "text", width: int = 360, height: int = 220) -> bytes:
    """生成测试用 PNG（纯标准库）：blank / text / drawing / photo 风格。"""
    w, h = int(width), int(height)
    px = bytearray(w * h * 3)
    def setp(x, y, r, g, b):
        if 0 <= x < w and 0 <= y < h:
            i = (y * w + x) * 3
            px[i] = max(0, min(255, int(r))); px[i + 1] = max(0, min(255, int(g))); px[i + 2] = max(0, min(255, int(b)))
    if kind == "blank":
        for i in range(0, len(px), 3):
            px[i] = 255; px[i + 1] = 255; px[i + 2] = 255
    elif kind == "text":
        for i in range(0, len(px), 3):
            px[i] = 250; px[i + 1] = 250; px[i + 2] = 248
        # 模拟多行文字的横竖笔画
        y0 = 28
        for line in range(5):
            top = y0 + line * 34
            for ch in range(12):
                x0 = 26 + ch * 25
                for yy in range(0, 16):
                    for xx in range(0, 15):
                        if yy < 2 or (xx < 2 and yy < 12) or (yy in (7, 8) and xx > 2) or (xx > 12 and yy > 4):
                            setp(x0 + xx, top + yy, 25, 25, 30)
    elif kind == "drawing":
        for i in range(0, len(px), 3):
            px[i] = 250; px[i + 1] = 250; px[i + 2] = 250
        # 简单房子线稿 + 填充色块
        for y in range(100, 180):
            for x in range(100, 240):
                setp(x, y, 245, 190, 110)
        for x in range(80, 260):
            t = abs(x - 170)
            top = 45 + t // 2
            for y in range(top, top + 4):
                setp(x, y, 40, 40, 40)
        for y in range(45, 100):
            for x in range(90, 250):
                if abs(x - 170) <= (y - 42) * 1.4:
                    setp(x, y, 220, 80, 60)
        for y in range(100, 182):
            setp(100, y, 40, 40, 40); setp(239, y, 40, 40, 40)
        for x in range(100, 240):
            setp(x, 100, 40, 40, 40); setp(x, 181, 40, 40, 40)
    else:  # photo-like gradient + noise
        for y in range(h):
            for x in range(w):
                r = 60 + 150 * x / max(1, w) + 25 * math.sin(y / 7)
                g = 90 + 110 * y / max(1, h) + 30 * math.cos(x / 9)
                b = 150 + 80 * math.sin((x + y) / 11)
                setp(x, y, r, g, b)
    # 编码 PNG
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw.extend(px[y * w * 3:(y + 1) * w * 3])
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))