"""纯 NumPy 视觉帧分析算子（从上层 ``amika_ng.vision`` 合并进自研主核）。

提供与摄像头/屏幕捕获解耦的纯数组接口：
- ``nearest_color`` / ``COLOR_NAMES``：主色调命名；
- ``analyze_rgb_array`` / ``analyze_frame_rgb``：亮度、对比度、清晰度、主色调、暗屏/纯色判断；
- ``motion_score_arrays`` / ``motion_score_rgb``：两帧抽样网格平均绝对差（0..1）；
- ``describe_stats``：把统计结果转成简洁中文画面描述。

本模块只依赖 NumPy，不导入 ctypes、cv2、Pillow 或任何采集后端。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

COLOR_NAMES = [
    ("红", (200, 50, 50)), ("橙", (230, 140, 40)), ("黄", (225, 210, 70)),
    ("绿", (70, 170, 80)), ("青", (60, 180, 190)), ("蓝", (60, 110, 210)),
    ("紫", (130, 80, 190)), ("粉", (230, 140, 180)), ("白", (235, 235, 235)),
    ("灰", (130, 130, 130)), ("黑", (25, 25, 25)), ("棕", (120, 80, 50)),
]


def nearest_color(r: float, g: float, b: float) -> str:
    """返回与给定 RGB 欧氏距离最近的中文颜色名。"""
    best, dist = "灰", 1e18
    for name, (cr, cg, cb) in COLOR_NAMES:
        d = (float(r) - cr) ** 2 + (float(g) - cg) ** 2 + (float(b) - cb) ** 2
        if d < dist:
            best, dist = name, d
    return best


def _as_rgb_array(rgb) -> np.ndarray:
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"RGB 图像形状必须为 HxWx3 或 HxWx4，实际 {arr.shape}")
    if arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ValueError("RGB 图像尺寸为空")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(arr[:, :, :3])


def analyze_rgb_array(rgb) -> dict:
    """分析 HxWx3（或 HxWx4，忽略 alpha）图像的基础画面统计。"""
    arr = _as_rgb_array(rgb)
    height, width = int(arr.shape[0]), int(arr.shape[1])
    # 大图按长边不超过 320 抽样以降低开销
    step = max(1, int(max(width, height) / 320))
    s = arr[::step, ::step, :].astype(np.float32)
    gray = 0.299 * s[:, :, 0] + 0.587 * s[:, :, 1] + 0.114 * s[:, :, 2]
    mean_rgb = s.reshape(-1, 3).mean(axis=0)
    lum = float(gray.mean() / 255.0)
    contrast = float(gray.std() / 255.0)
    if gray.shape[0] > 2 and gray.shape[1] > 2:
        gx = np.abs(np.diff(gray, axis=1)).mean()
        gy = np.abs(np.diff(gray, axis=0)).mean()
        sharp = float((gx + gy) / 255.0)
    else:
        sharp = 0.0
    return {
        "width": width, "height": height,
        "brightness": round(lum, 3), "contrast": round(contrast, 3),
        "sharpness": round(sharp, 4),
        "dominant": nearest_color(float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2])),
        "mean_rgb": [int(round(float(v))) for v in mean_rgb],
        "dark": lum < 0.08, "bright": lum > 0.92,
        "uniform": contrast < 0.015,
    }


def analyze_frame_rgb(rgb_bytes: bytes, width: int, height: int) -> dict:
    """分析 top-down RGB24 原始字节帧；字节数不匹配时抛 ValueError。"""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError(f"帧尺寸无效: {width}x{height}")
    need = width * height * 3
    if len(rgb_bytes) != need:
        raise ValueError(f"RGB 帧字节数不匹配: {len(rgb_bytes)} != {need}")
    arr = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape(height, width, 3)
    return analyze_rgb_array(arr)


def motion_score_arrays(prev, cur) -> float:
    """两帧 uint8 RGB 数组的 64x36 抽样网格平均绝对差（0..1）。"""
    if prev is None or cur is None:
        return 0.0
    a = np.asarray(prev)
    b = np.asarray(cur)
    if a.ndim != 3 or b.ndim != 3 or a.shape[:2] != b.shape[:2] or a.shape[2] < 3 or b.shape[2] < 3:
        return 0.0
    height, width = int(a.shape[0]), int(a.shape[1])
    if height <= 0 or width <= 0:
        return 0.0
    ys = np.linspace(0, height - 1, 36).astype(int)
    xs = np.linspace(0, width - 1, 64).astype(int)
    sa = a[ys][:, xs, :3].astype(np.float32)
    sb = b[ys][:, xs, :3].astype(np.float32)
    return float(np.mean(np.abs(sa - sb)) / 255.0)


def motion_score_rgb(prev_rgb: bytes, cur_rgb: bytes, width: int, height: int) -> float:
    """两帧 top-down RGB24 原始字节帧之间的运动分数；形状/长度不符返回 0。"""
    width, height = int(width), int(height)
    need = width * height * 3
    if prev_rgb is None or cur_rgb is None:
        return 0.0
    if width <= 0 or height <= 0 or len(prev_rgb) != need or len(cur_rgb) != need:
        return 0.0
    a = np.frombuffer(prev_rgb, dtype=np.uint8).reshape(height, width, 3)
    b = np.frombuffer(cur_rgb, dtype=np.uint8).reshape(height, width, 3)
    return motion_score_arrays(a, b)


def describe_stats(stats: dict, motion: Optional[float] = None) -> str:
    """把画面统计和可选运动分数描述成一句简洁中文。"""
    b = float(stats.get("brightness", 0.0))
    tone = "很暗" if b < 0.15 else ("偏暗" if b < 0.35 else ("偏亮" if b > 0.75 else "亮度适中"))
    parts = [f"{stats.get('width', 0)}×{stats.get('height', 0)} 画面", tone,
             f"主色调偏{stats.get('dominant', '灰')}"]
    if stats.get("uniform"):
        parts.append("画面几乎纯色（可能被遮挡或黑屏）")
    elif stats.get("sharpness", 0) < 0.015:
        parts.append("画面较模糊")
    elif stats.get("sharpness", 0) > 0.08:
        parts.append("细节清晰")
    if motion is not None:
        parts.append("检测到明显运动" if motion > 0.045 else ("有轻微变化" if motion > 0.012 else "画面静止"))
    return "，".join(parts) + "。"

# ============================================================================
# 图文理解（从上层 vision_engine 合并进纯 NumPy 主核）
# ============================================================================

IMAGE_COLOR_NAMES = [
    ("白色", (245, 245, 245)), ("黑色", (20, 20, 20)), ("灰色", (128, 128, 128)),
    ("红色", (210, 45, 45)), ("橙色", (235, 140, 40)), ("黄色", (235, 210, 60)),
    ("绿色", (60, 160, 80)), ("青色", (50, 175, 185)), ("蓝色", (50, 95, 200)),
    ("紫色", (135, 70, 180)), ("粉色", (235, 145, 175)), ("棕色", (130, 85, 50)),
]


def nearest_image_color(r: float, g: float, b: float) -> str:
    """图文分析用的长颜色名（保持 vision_engine 原有输出）。"""
    best, dist = "灰色", 1e18
    for name, (cr, cg, cb) in IMAGE_COLOR_NAMES:
        d = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if d < dist:
            best, dist = name, d
    return best


def hex_color(r, g, b) -> str:
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


def quant_key(r, g, b, levels: int = 6):
    return (min(levels - 1, int(r) * levels // 256),
            min(levels - 1, int(g) * levels // 256),
            min(levels - 1, int(b) * levels // 256))


def sample_pixels(width: int, height: int, rgb, alpha=None, max_side: int = 240):
    """按长边 <= max_side 抽样 RGB24 字节，返回 (pixels, alphas, sw, sh, step)。"""
    w, h = int(width), int(height)
    step = max(1, int(math.ceil(max(w, h) / max_side)))
    sw = max(1, (w + step - 1) // step)
    sh = max(1, (h + step - 1) // step)
    pixels = []
    alphas = []
    for y in range(0, h, step):
        base = y * w * 3
        abase = y * w
        for x in range(0, w, step):
            i = base + x * 3
            pixels.append((rgb[i], rgb[i + 1], rgb[i + 2]))
            if alpha is not None:
                alphas.append(alpha[abase + x])
    return pixels, alphas, sw, sh, step


def dominant_colors(pixels: list[tuple[int, int, int]], top_k: int = 5) -> list[dict]:
    buckets: dict[tuple, list] = {}
    total = max(1, len(pixels))
    for r, g, b in pixels:
        key = quant_key(r, g, b, 8)
        item = buckets.get(key)
        if item is None:
            buckets[key] = [1, r, g, b]
        else:
            item[0] += 1; item[1] += r; item[2] += g; item[3] += b
    ordered = sorted(buckets.values(), key=lambda v: -v[0])[:top_k]
    out = []
    for count, sr, sg, sb in ordered:
        r, g, b = sr / count, sg / count, sb / count
        out.append({"hex": hex_color(r, g, b), "rgb": [int(round(r)), int(round(g)), int(round(b))],
                    "name": nearest_image_color(r, g, b), "ratio": round(count / total, 4)})
    return out


_SCRIPT_RANGES = [
    ("Han", lambda ch: "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf"),
    ("Hiragana", lambda ch: "\u3040" <= ch <= "\u309f"),
    ("Katakana", lambda ch: "\u30a0" <= ch <= "\u30ff"),
    ("Hangul", lambda ch: "\uac00" <= ch <= "\ud7af" or "\u1100" <= ch <= "\u11ff"),
    ("Cyrillic", lambda ch: "\u0400" <= ch <= "\u04ff"),
    ("Arabic", lambda ch: "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f"),
    ("Hebrew", lambda ch: "\u0590" <= ch <= "\u05ff"),
    ("Devanagari", lambda ch: "\u0900" <= ch <= "\u097f"),
    ("Thai", lambda ch: "\u0e00" <= ch <= "\u0e7f"),
    ("Greek", lambda ch: "\u0370" <= ch <= "\u03ff"),
    ("Latin", lambda ch: ("a" <= ch.lower() <= "z") or ("\u00c0" <= ch <= "\u024f")),
]


def detect_scripts(text: str) -> list[str]:
    """识别文本包含的书写系统（按字符数降序）。"""
    s = str(text or "")
    counts: dict[str, int] = {}
    for ch in s:
        if ch.isspace() or ch.isdigit():
            continue
        for name, pred in _SCRIPT_RANGES:
            if pred(ch):
                counts[name] = counts.get(name, 0) + 1
                break
    return [k for k, _ in sorted(counts.items(), key=lambda kv: -kv[1])]


def analyze_image_arrays(width: int, height: int, rgb, alpha=None,
                         max_side: int = 240) -> dict:
    """对 RGB24 原始字节做图文理解，返回分类/置信度/主色/统计等纯数据。

    识别空白图、文字图片/文档截图、绘画/插画/线稿、照片/复杂图像；不涉及文件读取、
    OCR 子进程或任何上层状态，供 ``amika_ng.vision_engine.analyze_image`` 委托调用。
    """
    width, height = int(width), int(height)
    pixels, alphas, sw, sh, step = sample_pixels(width, height, rgb, alpha, max_side=max_side)
    n = max(1, len(pixels))
    alpha_vals = alphas if alphas else None
    if alpha_vals:
        transparent_ratio = sum(1 for a in alpha_vals if a < 16) / n
        visible_pixels = []
        for (r, g, b), a in zip(pixels, alpha_vals):
            if a < 16:
                visible_pixels.append((255, 255, 255))
            else:
                af = a / 255.0
                visible_pixels.append((int(r * af + 255 * (1 - af)), int(g * af + 255 * (1 - af)),
                                       int(b * af + 255 * (1 - af))))
        pixels = visible_pixels
    else:
        transparent_ratio = 0.0
    mean_r = sum(p[0] for p in pixels) / n
    mean_g = sum(p[1] for p in pixels) / n
    mean_b = sum(p[2] for p in pixels) / n
    lums = [(0.299 * r + 0.587 * g + 0.114 * b) / 255.0 for r, g, b in pixels]
    mean_lum = sum(lums) / n
    var_lum = sum((v - mean_lum) ** 2 for v in lums) / n
    contrast = math.sqrt(max(0.0, var_lum))
    sat = sum((max(p) - min(p)) / 255.0 for p in pixels) / n
    white_ratio = sum(1 for (r, g, b), l in zip(pixels, lums)
                      if l > 0.88 and (max(r, g, b) - min(r, g, b)) < 45) / n
    dark_ratio = sum(1 for l in lums if l < 0.18) / n
    colors = dominant_colors(pixels)
    unique_quant = len({quant_key(r, g, b, 10) for r, g, b in pixels})
    bins = {}
    for r, g, b in pixels:
        k = quant_key(r, g, b, 6)
        bins[k] = bins.get(k, 0) + 1
    entropy = 0.0
    for c in bins.values():
        p = c / n
        entropy -= p * math.log2(p)
    max_entropy = math.log2(max(2, min(n, 6 ** 3)))
    entropy_norm = max(0.0, min(1.0, entropy / max_entropy)) if max_entropy else 0.0
    grid_lum = []
    for y in range(sh):
        row = lums[y * sw:(y + 1) * sw]
        if len(row) < sw:
            row = row + [1.0] * (sw - len(row))
        grid_lum.append(row)
    gray_pixels = grid_lum
    edge_count = 0
    strong_edge = 0
    total_edges = 0
    for y in range(sh):
        for x in range(sw):
            c = gray_pixels[y][x]
            if x + 1 < sw:
                d = abs(c - gray_pixels[y][x + 1]); total_edges += 1
                if d > 0.08:
                    edge_count += 1
                if d > 0.22:
                    strong_edge += 1
            if y + 1 < sh:
                d = abs(c - gray_pixels[y + 1][x]); total_edges += 1
                if d > 0.08:
                    edge_count += 1
                if d > 0.22:
                    strong_edge += 1
    edge_density = edge_count / max(1, total_edges)
    strong_edge_ratio = strong_edge / max(1, total_edges)
    unique_ratio = unique_quant / max(1, n)
    is_blank = (transparent_ratio >= 0.98) or (contrast < 0.022) or (unique_quant <= 2 and contrast < 0.05)
    blank_kind = None
    if is_blank:
        if transparent_ratio >= 0.98:
            blank_kind = "transparent"
        elif mean_lum > 0.94:
            blank_kind = "white"
        elif mean_lum < 0.06:
            blank_kind = "black"
        else:
            blank_kind = "solid"
    has_text = False
    text_lines = 0
    text_regions: list[list[int]] = []
    text_confidence = 0.0
    text_density = 0.0
    if not is_blank and contrast > 0.06:
        light_bg = white_ratio > 0.32 or mean_lum > 0.72
        dark_bg = dark_ratio > 0.42 and mean_lum < 0.42
        bg_lum = 1.0 if light_bg else (0.0 if dark_bg else mean_lum)
        ink_thresh = 0.30
        ink_rows: list[int] = []
        for y in range(sh):
            cnt = 0
            for x in range(sw):
                if abs(gray_pixels[y][x] - bg_lum) > ink_thresh:
                    cnt += 1
            ink_rows.append(cnt)
        ink_total = sum(ink_rows)
        text_density = ink_total / max(1, n)
        min_ink_row = max(1, int(sw * 0.012))
        bands = []
        start = None
        for y, cnt in enumerate(ink_rows):
            active = cnt >= min_ink_row
            if active and start is None:
                start = y
            elif not active and start is not None:
                if y - start >= 1:
                    bands.append((start, y))
                start = None
        if start is not None:
            bands.append((start, sh))
        merged = []
        for b in bands:
            if merged and b[0] - merged[-1][1] <= 1:
                merged[-1] = (merged[-1][0], b[1])
            else:
                merged.append(b)
        bands = merged
        run_counts = []
        for y0, y1 in bands[:20]:
            mid = (y0 + y1) // 2
            runs = 0
            in_run = False
            for x in range(sw):
                dark = abs(gray_pixels[mid][x] - bg_lum) > ink_thresh
                if dark and not in_run:
                    runs += 1
                in_run = dark
            run_counts.append(runs)
        band_heights = [y1 - y0 for y0, y1 in bands]
        if bands:
            mean_bh = sum(band_heights) / len(band_heights)
            bh_cv = (math.sqrt(sum((h - mean_bh) ** 2 for h in band_heights) / len(band_heights))
                     / max(1e-6, mean_bh))
            multi_runs = sum(1 for r in run_counts if r >= 3) / max(1, len(run_counts))
            score = 0.0
            if len(bands) >= 2:
                score += 0.35
            elif len(bands) == 1 and mean_bh < sh * 0.2:
                score += 0.18
            if bh_cv < 0.75:
                score += 0.2
            score += 0.25 * multi_runs
            if light_bg or dark_bg:
                score += 0.12
            if 0.003 <= text_density <= 0.42:
                score += 0.13
            if strong_edge_ratio > 0.35:
                score -= 0.15
            if entropy_norm > 0.78 and unique_quant > 600:
                score -= 0.2
            eligible = (len(bands) >= 2) or (
                len(bands) == 1 and mean_bh < sh * 0.14 and text_density < 0.12 and multi_runs >= 0.8)
            if len(bands) >= 2 and mean_bh < sh * 0.35 and 0.004 <= text_density <= 0.42 and eligible:
                has_text = score >= 0.58
                text_confidence = max(0.0, min(0.98, score))
            elif len(bands) == 1 and score >= 0.62 and eligible:
                has_text = True
                text_confidence = max(0.0, min(0.9, score))
            if has_text:
                text_lines = len(bands)
                text_regions = []
                for y0, y1 in bands[:40]:
                    xs = [x for x in range(sw)
                          if abs(gray_pixels[min(sh - 1, (y0 + y1) // 2)][x] - bg_lum) > ink_thresh]
                    if xs:
                        rx = int(min(xs) * step); rw = int((max(xs) - min(xs) + 1) * step)
                        ry = int(y0 * step); rh = int(max(1, (y1 - y0)) * step)
                        text_regions.append([rx, ry, min(width - rx, rw), min(height - ry, rh)])
    is_drawing = False
    drawing_confidence = 0.0
    if not is_blank:
        flatness = 1.0 - min(1.0, unique_quant / max(24.0, n * 0.35))
        line_like = strong_edge_ratio > 0.035 and contrast > 0.12
        palette_small = unique_quant <= 180 or entropy_norm < 0.62
        score_draw = 0.0
        if palette_small:
            score_draw += 0.25
        if flatness > 0.45:
            score_draw += 0.2
        if line_like:
            score_draw += 0.22
        if white_ratio > 0.25 or dark_ratio > 0.25:
            score_draw += 0.12
        if sat > 0.08:
            score_draw += 0.1
        if unique_quant > 600 and entropy_norm > 0.78:
            score_draw -= 0.35
        if has_text:
            score_draw -= 0.18
        is_drawing = score_draw >= 0.52
        drawing_confidence = max(0.0, min(0.95, score_draw))
    is_photo = False
    photo_confidence = 0.0
    if not is_blank and not is_drawing and not has_text:
        score_photo = 0.0
        if unique_quant > 250:
            score_photo += 0.3
        if entropy_norm > 0.62:
            score_photo += 0.25
        if sat > 0.12:
            score_photo += 0.15
        if edge_density > 0.02:
            score_photo += 0.12
        if contrast > 0.1:
            score_photo += 0.1
        if white_ratio > 0.55 and unique_quant < 400:
            score_photo -= 0.2
        is_photo = score_photo >= 0.5
        photo_confidence = max(0.0, min(0.95, score_photo))
    if is_blank:
        classification = "blank"
        label = {"white": "空白图片（纯白）", "black": "空白图片（纯黑）",
                 "transparent": "空白图片（透明）", "solid": "空白图片（纯色）"}.get(blank_kind, "空白图片")
        confidence = 0.98
    elif has_text:
        classification = "text"
        label = "文字图片 / 文档截图"
        confidence = round(text_confidence, 3)
    elif is_drawing:
        classification = "drawing"
        if white_ratio > 0.45 and unique_quant <= 80:
            label = "线稿 / 简笔画 / 示意图"
        elif unique_quant <= 200 and entropy_norm < 0.55:
            label = "插画 / 绘画（平涂风格）"
        else:
            label = "绘画 / 插画"
        confidence = round(drawing_confidence, 3)
    elif is_photo:
        classification = "photo"
        label = "照片 / 复杂彩色图像"
        confidence = round(photo_confidence, 3)
    else:
        classification = "other"
        label = "一般图像"
        confidence = 0.5
    dom_names = [c["name"] for c in colors[:3]]
    stats = {
        "brightness": round(mean_lum, 4), "contrast": round(contrast, 4), "saturation": round(sat, 4),
        "edge_density": round(edge_density, 4), "strong_edge_ratio": round(strong_edge_ratio, 4),
        "white_ratio": round(white_ratio, 4), "dark_ratio": round(dark_ratio, 4),
        "transparent_ratio": round(transparent_ratio, 4), "unique_colors_quantized": unique_quant,
        "color_entropy": round(entropy_norm, 4),
        "mean_rgb": [int(round(mean_r)), int(round(mean_g)), int(round(mean_b))],
        "dominant": nearest_image_color(mean_r, mean_g, mean_b),
        "sampled_pixels": n, "step": step,
    }
    parts = []
    if is_blank:
        parts.append({"white": "画面为纯白色，没有可识别内容",
                      "black": "画面为纯黑色，没有可识别内容",
                      "transparent": "画面完全透明，没有可见内容",
                      "solid": f"画面为单一纯色（主色{dom_names[0] if dom_names else '未知'}），没有可识别内容"}.get(blank_kind, "空白画面"))
    elif has_text:
        parts.append(f"识别为文字图片/文档截图，约 {text_lines} 行文字区域，文字像素占比约 {text_density * 100:.1f}%")
        parts.append("支持中文/英文/俄文/日文/韩文/阿拉伯文/希伯来文/印地文/泰文等多语言文字区域检测；已定位文字行区域")
    elif is_drawing:
        style = "线稿/简笔画" if ("线稿" in label) else "插画/绘画"
        parts.append(f"识别为{style}：色块较简洁（量化颜色 {unique_quant} 种），边缘较清晰，主色为{'、'.join(dom_names)}")
    elif is_photo:
        parts.append(f"识别为照片/复杂彩色图像：色彩过渡丰富（颜色熵 {entropy_norm:.2f}），主色为{'、'.join(dom_names)}")
    else:
        parts.append(f"一般图像：{width}×{height}，主色为{'、'.join(dom_names)}")
    return {
        "classification": classification, "label": label, "confidence": confidence,
        "description": "；".join(parts) + "。",
        "blank": is_blank, "blank_kind": blank_kind, "has_text": has_text,
        "text_lines": text_lines, "text_regions": text_regions, "text_density": round(text_density, 4),
        "is_drawing": is_drawing, "is_photo": is_photo,
        "dominant_colors": colors, "stats": stats,
    }
