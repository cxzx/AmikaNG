"""开发期工具：生成 3D 龙女（东方青龙 · 真人感）面部贴图图集。

运行（需要 Pillow，仅开发机使用，运行时不依赖 Pillow）：
    python scripts/gen_pet_face_atlas.py

0.23.0：从动漫大眼改为接近真人的东方青龙少女五官——
丹凤眼（青玉虹膜 + 金环）、远山眉、自然鼻梁与鼻翼、唇珠分明的朱唇、
柔和面部轮廓光影；额头保留青色龙鳞/云纹印记。
图集结构 tiles[eye_state, mouth_state, y, x, rgba]（uint8）：
  eye_state   : 0 睁眼 / 1 半闭 / 2 闭眼 / 3 开心弯眼
  mouth_state : 0 闭合 / 1 微张 / 2 半开 / 3 大张
每张 1024x512，UV 覆盖头部椭球正面半球（az∈[-90°,90°]，elev∈[-90°,90°]）。
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "amika_ng", "assets", "pet", "face_atlas.npz")
PREVIEW_DIR = os.path.join(os.path.dirname(ROOT), "_pet_face_preview")

SS = 2
DESIGN = 1024 * SS
SPAN = 1.5
S = DESIGN / SPAN
CX = CY = DESIGN / 2.0
S_DESIGN = 1024 / SPAN
RX, RY = 0.46, 0.48

# 东方青龙配色：冷白暖肤 + 青玉虹膜 + 墨蓝眉睫 + 朱唇
SKIN = (247, 224, 205, 255)
SKIN_SHADOW = (196, 150, 132)
SKIN_HI = (255, 242, 230)
SCLERA = (250, 250, 252, 255)
IRIS_LIMB = (20, 54, 66, 255)
IRIS_DARK = (28, 88, 102, 255)
IRIS_MID = (54, 148, 156, 255)
IRIS_BRIGHT = (128, 216, 208, 255)
IRIS_LIGHT = (206, 247, 236, 255)
IRIS_GOLD = (226, 188, 96, 255)
PUPIL = (10, 24, 30, 255)
LASH = (22, 26, 34, 255)
LASH_SOFT = (110, 96, 102, 170)
BROW = (34, 42, 54, 235)
CREASE = (178, 122, 108, 150)
MOUTH_DARK = (116, 42, 54, 255)
MOUTH_LINE = (150, 82, 86, 235)
LIP_TOP = (190, 86, 92, 235)
LIP_BOTTOM = (214, 112, 112, 240)
LIP_HI = (255, 206, 200, 150)
TONGUE = (226, 128, 140, 255)
TEETH = (246, 242, 236, 255)


def _px(x: float, y: float) -> tuple[float, float]:
    return CX + x * S, CY - y * S


def _layer() -> Image.Image:
    return Image.new("RGBA", (DESIGN, DESIGN), (0, 0, 0, 0))


def _comp(base: Image.Image, layer: Image.Image) -> Image.Image:
    return Image.alpha_composite(base, layer)


def _el(layer: Image.Image, cx: float, cy: float, rx: float, ry: float, fill=None, outline=None, width: float = 0.0):
    d = ImageDraw.Draw(layer)
    px, py = _px(cx, cy)
    box = [px - rx * S, py - ry * S, px + rx * S, py + ry * S]
    d.ellipse(box, fill=fill, outline=outline, width=max(1, int(round(width * S))) if outline else 0)


def _curve(layer: Image.Image, pts: list[tuple[float, float]], fill, width: float):
    d = ImageDraw.Draw(layer)
    pix = [_px(x, y) for x, y in pts]
    w = max(1, int(round(width * S)))
    d.line(pix, fill=fill, width=w, joint="curve")
    r = w / 2.0
    for (x, y) in (pix[0], pix[-1]):
        d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _poly(layer: Image.Image, pts: list[tuple[float, float]], fill):
    d = ImageDraw.Draw(layer)
    d.polygon([_px(x, y) for x, y in pts], fill=fill)


def _rotate(layer: Image.Image, deg: float, center: tuple[float, float]) -> Image.Image:
    if abs(deg) < 1e-6:
        return layer
    return layer.rotate(deg, center=_px(*center), resample=Image.BICUBIC)


def _gauss_mask(xx: np.ndarray, yy: np.ndarray, cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
    return np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2))


def _skin_base() -> Image.Image:
    """带真实面部明暗的肤色底图（额头/颧骨/鼻梁高光，眼窝/下颌/太阳穴柔和阴影）。"""
    yy, xx = np.mgrid[0:DESIGN, 0:DESIGN]
    x = (xx - CX) / S
    y = (CY - yy) / S
    base = np.array(SKIN[:3], dtype=np.float32) * np.ones((DESIGN, DESIGN, 1), dtype=np.float32)
    hi = np.array(SKIN_HI, dtype=np.float32)
    sh = np.array(SKIN_SHADOW, dtype=np.float32)

    light = (0.55 * _gauss_mask(x, y, 0.0, 0.16, 0.22, 0.16)
             + 0.50 * _gauss_mask(x, y, 0.0, -0.04, 0.055, 0.16)
             + 0.30 * _gauss_mask(x, y, -0.23, -0.11, 0.095, 0.055)
             + 0.30 * _gauss_mask(x, y, 0.23, -0.11, 0.095, 0.055)
             + 0.25 * _gauss_mask(x, y, 0.0, -0.30, 0.07, 0.045))
    shadow = (0.34 * _gauss_mask(x, y, 0.0, -0.36, 0.26, 0.08)
              + 0.26 * _gauss_mask(x, y, -0.33, 0.02, 0.09, 0.25)
              + 0.26 * _gauss_mask(x, y, 0.33, 0.02, 0.09, 0.25)
              + 0.24 * _gauss_mask(x, y, -0.165, -0.030, 0.10, 0.070)
              + 0.24 * _gauss_mask(x, y, 0.165, -0.030, 0.10, 0.070)
              + 0.20 * _gauss_mask(x, y, 0.0, -0.135, 0.055, 0.030)
              + 0.16 * _gauss_mask(x, y, 0.0, -0.335, 0.13, 0.045)
              + 0.10 * _gauss_mask(x, y, 0.0, 0.42, 0.55, 0.05))
    light = np.clip(light, 0.0, 1.0)[..., None]
    shadow = np.clip(shadow, 0.0, 1.0)[..., None]
    rgb = base * (1.0 - light * 0.42) + hi * (light * 0.42)
    rgb = rgb * (1.0 - shadow * 0.38) + sh * (shadow * 0.38)

    # 轻微皮肤纹理（细颗粒，避免塑料感）
    rng = np.random.default_rng(20261220)
    grain = rng.normal(0.0, 1.7, size=(DESIGN, DESIGN, 1)).astype(np.float32)
    rgb = np.clip(rgb + grain, 0.0, 255.0)
    alpha = np.full((DESIGN, DESIGN, 1), 255.0, dtype=np.float32)
    return Image.fromarray(np.concatenate([rgb, alpha], axis=2).astype(np.uint8), "RGBA")


def _soft_blush(base: Image.Image, cx: float, cy: float, rx: float, ry: float, strength: float = 1.0):
    lay = _layer()
    for k, a in ((1.0, 10), (0.80, 12), (0.60, 16), (0.42, 20), (0.26, 26)):
        _el(lay, cx, cy, rx * k, ry * k, (238, 140, 140, int(a * strength)))
    return Image.alpha_composite(base, lay)


def _clip_alpha(layer: Image.Image, mask: Image.Image) -> Image.Image:
    arr = np.asarray(layer).copy()
    m = np.asarray(mask)[:, :, 3].astype(np.float32) / 255.0
    arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * m).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def _iris(layer: Image.Image, ex: float, ey: float, r: float):
    """青玉色虹膜：外环深青、中环翠青、下缘透光、金色内环 + 瞳孔 + 高光。"""
    _el(layer, ex, ey, r * 1.06, r * 1.06, IRIS_LIMB)
    _el(layer, ex, ey, r * 0.96, r * 0.96, IRIS_DARK)
    _el(layer, ex, ey + r * 0.10, r * 0.86, r * 0.80, IRIS_MID)
    _el(layer, ex, ey - r * 0.36, r * 0.70, r * 0.46, IRIS_BRIGHT)
    _el(layer, ex, ey - r * 0.58, r * 0.44, r * 0.20, IRIS_LIGHT)
    _el(layer, ex, ey, r * 0.46, r * 0.46, None, outline=IRIS_GOLD, width=r * 0.085)
    _el(layer, ex, ey, r * 0.34, r * 0.43, PUPIL)
    _el(layer, ex, ey + r * 0.26, r * 0.42, r * 0.24, (8, 24, 30, 120))
    _el(layer, ex - r * 0.36, ey + r * 0.42, r * 0.24, r * 0.26, (255, 255, 255, 250))
    _el(layer, ex + r * 0.42, ey - r * 0.34, r * 0.12, r * 0.14, (255, 255, 255, 220))
    _el(layer, ex - r * 0.06, ey - r * 0.66, r * 0.20, r * 0.07, (255, 255, 255, 140))


def _eye_curves(ex: float, ey: float, side: float, hw: float, hh: float, n: int = 40):
    top, bot = [], []
    for i in range(n + 1):
        t = i / n
        x = ex - side * hw * math.cos(math.pi * t)
        top.append((x, ey + hh * math.sin(math.pi * t) * (0.80 + 0.20 * t) + 0.012 * (t ** 3)))
        bot.append((x, ey - hh * 0.60 * math.sin(math.pi * t) * (0.90 + 0.10 * t)))
    return top, bot


def _eye_lashes(layer: Image.Image, ex: float, ey: float, side: float, hw: float, hh: float):
    top, bot = _eye_curves(ex, ey, side, hw, hh)
    n = len(top) - 1
    outer, inner = [], []
    for i, (x, y) in enumerate(top):
        t = i / n
        thick = 0.0035 + 0.0085 * (t ** 1.6)
        outer.append((x, y + thick))
        inner.append((x, y - 0.001))
    _poly(layer, outer + list(reversed(inner)), LASH)
    # 外眼角细长上挑
    ox, oy = top[-1]
    _curve(layer, [(ox - side * hw * 0.10, oy + 0.002), (ox + side * hw * 0.16, oy + 0.015),
                   (ox + side * hw * 0.30, oy + 0.032)], LASH, 0.0075)
    for k in range(3):
        bx, by = top[int(n * (0.78 + 0.06 * k))]
        _curve(layer, [(bx, by + 0.004), (bx + side * (0.014 + 0.004 * k), by + 0.022 + 0.005 * k)], LASH, 0.005)
    # 下睑极淡线
    lower = [(x, y) for x, y in bot if True]
    _curve(layer, lower[n // 6: n - 1], LASH_SOFT, 0.003)


def _draw_open_eye(base: Image.Image, ex: float, ey: float, side: float) -> Image.Image:
    hw, hh = 0.070, 0.050
    top, bot = _eye_curves(ex, ey, side, hw, hh)
    shape = top + list(reversed(bot))
    m_lay = _layer()
    _poly(m_lay, shape, (255, 255, 255, 255))
    eye = _layer()
    _poly(eye, shape, SCLERA)
    _iris(eye, ex + side * 0.002, ey + 0.002, 0.043)
    eye = _clip_alpha(eye, m_lay)
    base = _comp(base, eye)
    lay = _layer()
    # 内眼角泪阜
    _el(lay, ex - side * hw * 0.93, ey - 0.001, 0.010, 0.008, (232, 168, 158, 190))
    # 双眼皮折痕
    crease = []
    for i in range(25):
        t = i / 24.0
        x = ex - side * hw * 0.98 * math.cos(math.pi * t)
        y = ey + hh * 1.18 * math.sin(math.pi * t) + 0.010 * (t ** 2) + 0.004
        crease.append((x, y))
    _curve(lay, crease, CREASE, 0.0045)
    _eye_lashes(lay, ex, ey, side, hw, hh)
    return _comp(base, lay)


def _draw_half_eye(base: Image.Image, ex: float, ey: float, side: float) -> Image.Image:
    hw, hh = 0.070, 0.050
    base = _draw_open_eye(base, ex, ey, side)
    lay = _layer()
    top, bot = _eye_curves(ex, ey, side, hw, hh)
    lid = [(ex - side * hw * 1.15, ey + 0.09), (ex + side * hw * 1.15, ey + 0.09)]
    lid += [(ex - side * hw * math.cos(math.pi * i / 24.0), ey - 0.002 + 0.006 * (1 - i / 24.0))
            for i in range(25)]
    _poly(lay, lid, SKIN)
    _curve(lay, [(x, ey - 0.002) for x in (ex - side * hw * math.cos(math.pi * i / 24.0) for i in range(25))],
           LASH, 0.012)
    return _comp(base, lay)


def _draw_closed_eye(base: Image.Image, ex: float, ey: float, side: float) -> Image.Image:
    hw, hh = 0.070, 0.050
    lay = _layer()
    pts = []
    for i in range(29):
        t = i / 28.0
        x = ex - side * hw * math.cos(math.pi * t)
        y = ey + 0.004 - 0.020 * math.sin(math.pi * t)
        pts.append((x, y))
    _curve(lay, pts, LASH, 0.012)
    ox = ex + side * hw * 0.98
    _curve(lay, [(ox, ey + 0.004), (ox + side * 0.022, ey - 0.012)], LASH, 0.007)
    _curve(lay, [(ex + side * hw * 0.62, ey - 0.008), (ex + side * (hw * 0.62 + 0.016), ey - 0.020)], LASH, 0.006)
    return _comp(base, lay)


def _draw_happy_eye(base: Image.Image, ex: float, ey: float, side: float) -> Image.Image:
    hw, hh = 0.070, 0.050
    lay = _layer()
    pts = []
    for i in range(27):
        t = i / 26.0
        x = ex - side * hw * math.cos(math.pi * t)
        y = ey - 0.004 + 0.030 * math.sin(math.pi * t)
        pts.append((x, y))
    _curve(lay, pts, LASH, 0.014)
    ox = ex + side * hw * 0.98
    _curve(lay, [(ox, ey - 0.002), (ox + side * 0.022, ey - 0.016)], LASH, 0.008)
    _soft = _layer()
    _el(_soft, ex, ey - 0.036, 0.044, 0.014, (238, 140, 140, 34))
    base = _comp(base, _soft)
    return _comp(base, lay)


def _draw_mouth(base: Image.Image, state: int) -> Image.Image:
    """真人唇形：唇峰 + 唇珠 + 下唇丰满，朱红渐层。"""
    mx, my = 0.0, -0.205
    lay = _layer()
    lip_w = 0.052
    upper = []
    for i in range(17):
        t = i / 16.0
        x = mx - lip_w + 2 * lip_w * t
        u = (x - mx) / lip_w
        y = my + 0.012 * (1.0 - u * u) + 0.010 * (abs(u) ** 1.5) - 0.008 * math.exp(-(u / 0.16) ** 2)
        upper.append((x, y))
    lower = []
    for i in range(17):
        t = i / 16.0
        x = mx + lip_w - 2 * lip_w * t
        u = (x - mx) / lip_w
        y = my - 0.026 * (1.0 - u * u) ** 0.85
        lower.append((x, y))
    if state == 0:
        _poly(lay, upper + lower, LIP_BOTTOM)
        _poly(lay, upper + [(mx + lip_w, my), (mx - lip_w, my)], LIP_TOP)
        pts = []
        for i in range(21):
            t = i / 20.0
            x = mx - lip_w + 2 * lip_w * t
            u = (x - mx) / lip_w
            y = my + 0.003 * (1.0 - u * u) - 0.004 * math.exp(-(u / 0.14) ** 2)
            pts.append((x, y))
        _curve(lay, pts, MOUTH_LINE, 0.0055)
        _el(lay, mx, my - 0.016, 0.018, 0.006, LIP_HI)
        _el(lay, mx, my - 0.040, 0.030, 0.008, (190, 142, 128, 80))
    elif state == 1:
        _el(lay, mx, my - 0.008, 0.030, 0.015, MOUTH_DARK)
        _el(lay, mx, my - 0.001, 0.022, 0.006, TEETH)
        _el(lay, mx, my - 0.018, 0.018, 0.007, TONGUE)
        _poly(lay, upper + [(mx + lip_w, my - 0.004), (mx - lip_w, my - 0.004)], LIP_TOP)
        pts = []
        for i in range(17):
            t = i / 16.0
            x = mx - lip_w + 2 * lip_w * t
            u = (x - mx) / lip_w
            y = my - 0.022 - 0.012 * (1.0 - u * u)
            pts.append((x, y))
        _curve(lay, pts, MOUTH_LINE, 0.005)
        _el(lay, mx, my - 0.034, 0.018, 0.005, LIP_HI)
    elif state == 2:
        _el(lay, mx, my - 0.016, 0.038, 0.030, MOUTH_DARK)
        _el(lay, mx, my - 0.002, 0.026, 0.006, TEETH)
        _el(lay, mx, my - 0.032, 0.024, 0.012, TONGUE)
        _poly(lay, upper + [(mx + lip_w, my - 0.006), (mx - lip_w, my - 0.006)], LIP_TOP)
        lo = []
        for i in range(17):
            t = i / 16.0
            x = mx + lip_w - 2 * lip_w * t
            u = (x - mx) / lip_w
            y = my - 0.034 - 0.018 * (1.0 - u * u) ** 0.85
            lo.append((x, y))
        _poly(lay, [(mx - lip_w, my - 0.034)] + lo, LIP_BOTTOM)
        _el(lay, mx, my - 0.046, 0.016, 0.005, LIP_HI)
    else:
        _el(lay, mx, my - 0.024, 0.045, 0.042, MOUTH_DARK)
        _el(lay, mx, my - 0.002, 0.030, 0.007, TEETH)
        _el(lay, mx, my - 0.046, 0.028, 0.016, TONGUE)
        _poly(lay, upper + [(mx + lip_w, my - 0.008), (mx - lip_w, my - 0.008)], LIP_TOP)
        lo = []
        for i in range(17):
            t = i / 16.0
            x = mx + lip_w - 2 * lip_w * t
            u = (x - mx) / lip_w
            y = my - 0.046 - 0.022 * (1.0 - u * u) ** 0.85
            lo.append((x, y))
        _poly(lay, [(mx - lip_w, my - 0.046)] + lo, LIP_BOTTOM)
        _el(lay, mx, my - 0.060, 0.015, 0.005, LIP_HI)
    return _comp(base, lay)


def _draw_nose(base: Image.Image) -> Image.Image:
    """写实鼻：柔和鼻梁侧影、鼻翼小弧度、鼻尖高光与鼻孔。"""
    lay = _layer()
    for side in (-1.0, 1.0):
        _curve(lay, [(side * 0.030, 0.030), (side * 0.044, -0.035), (side * 0.052, -0.085)],
               (196, 150, 134, 65), 0.012)
        _el(lay, side * 0.043, -0.106, 0.024, 0.016, (208, 162, 146, 70))
        _el(lay, side * 0.036, -0.116, 0.012, 0.006, (146, 100, 88, 120))
    _el(lay, 0.0, -0.090, 0.016, 0.012, (255, 246, 236, 110))
    _curve(lay, [(0.0, -0.138), (0.0, -0.158)], (196, 150, 136, 80), 0.008)
    _el(lay, 0.0, -0.124, 0.030, 0.006, (190, 140, 126, 70))
    return _comp(base, lay)


def _draw_qinglong_mark(base: Image.Image) -> Image.Image:
    """额头青龙印记：青色鳞纹 + 金色描边，克制不夸张。"""
    lay = _layer()
    _poly(lay, [(0.0, 0.245), (0.050, 0.190), (0.0, 0.135), (-0.050, 0.190)], (42, 128, 146, 205))
    _poly(lay, [(0.0, 0.225), (0.030, 0.190), (0.0, 0.155), (-0.030, 0.190)], (144, 226, 222, 230))
    _poly(lay, [(0.0, 0.205), (0.016, 0.190), (0.0, 0.175), (-0.016, 0.190)], (226, 188, 96, 240))
    for side in (-1.0, 1.0):
        _curve(lay, [(side * 0.058, 0.205), (side * 0.095, 0.218), (side * 0.125, 0.196)],
               (42, 128, 146, 150), 0.009)
        _curve(lay, [(side * 0.062, 0.180), (side * 0.100, 0.166), (side * 0.132, 0.176)],
               (42, 128, 146, 120), 0.007)
    return _comp(base, lay)


def _draw_brows(base: Image.Image) -> Image.Image:
    """远山眉：细长柔和、眉头淡眉尾收（真人眉形）。"""
    for side in (-1.0, 1.0):
        lay = _layer()
        for k, (w, a) in enumerate(((0.013, 80), (0.009, 120), (0.005, 150))):
            pts = []
            for i in range(25):
                t = i / 24.0
                x = side * (0.080 + 0.195 * t)
                arch = math.sin(math.pi * min(1.0, t * 1.15)) * 0.022
                y = 0.070 + arch - 0.020 * t + 0.005 * (t ** 3)
                pts.append((x, y))
            _curve(lay, pts, (52, 54, 66, a), w)
        # 眉头淡绒毛
        for k in range(8):
            t = k / 8.0
            x = side * (0.078 + 0.028 * t)
            _curve(lay, [(x, 0.072), (x + side * 0.007, 0.088)], (60, 60, 72, 70), 0.0035)
        base = _comp(base, lay)
    return base


def draw_face(eye_state: int, mouth_state: int) -> Image.Image:
    img = _skin_base()
    lay = _layer()
    for side in (-1.0, 1.0):
        _el(lay, side * 0.165, -0.022, 0.090, 0.060, (202, 156, 140, 55))
    img = _comp(img, lay)
    for side in (-1.0, 1.0):
        img = _soft_blush(img, side * 0.245, -0.135, 0.080, 0.042, strength=0.85)
    img = _draw_qinglong_mark(img)
    img = _draw_brows(img)
    for side in (-1.0, 1.0):
        ex, ey = side * 0.165, -0.032
        if eye_state == 0:
            img = _draw_open_eye(img, ex, ey, side)
        elif eye_state == 1:
            img = _draw_half_eye(img, ex, ey, side)
        elif eye_state == 2:
            img = _draw_closed_eye(img, ex, ey, side)
        else:
            img = _draw_happy_eye(img, ex, ey, side)
    img = _draw_nose(img)
    img = _draw_mouth(img, mouth_state)
    return img


def map_to_tile(design: Image.Image) -> np.ndarray:
    """把正交设计图映射到头部椭球正面半球的 equirect 贴图（1024x512 RGBA）。"""
    small = design.resize((1024, 1024), Image.LANCZOS)
    arr = np.asarray(small, dtype=np.uint8)
    H, W = 512, 1024
    u = (np.arange(W) + 0.5) / W
    v = (np.arange(H) + 0.5) / H
    az = (u - 0.5) * math.pi
    el = (0.5 - v) * math.pi
    AZ, EL = np.meshgrid(az, el)
    nx = np.sin(AZ) * np.cos(EL)
    ny = np.sin(EL)
    dx = RX * nx
    dy = RY * ny
    px = np.clip(np.rint(512 + dx * S_DESIGN).astype(np.int32), 0, 1023)
    py = np.clip(np.rint(512 - dy * S_DESIGN).astype(np.int32), 0, 1023)
    return arr[py, px].copy()


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    tiles = np.zeros((4, 4, 512, 1024, 4), dtype=np.uint8)
    for e in range(4):
        for m in range(4):
            design = draw_face(e, m)
            tiles[e, m] = map_to_tile(design)
            if m == 0:
                design.resize((640, 640), Image.LANCZOS).save(os.path.join(PREVIEW_DIR, f"design_eye{e}.png"))
    np.savez_compressed(OUT, tiles=tiles)
    sheet = Image.new("RGB", (1024, 512 * 4), (40, 44, 60))
    for e in range(4):
        for m in range(4):
            tile = Image.fromarray(tiles[e, m, :, :, :3]).resize((256, 128), Image.LANCZOS)
            sheet.paste(tile, (m * 256, e * 128))
    sheet.save(os.path.join(PREVIEW_DIR, "sheet.png"))
    print("saved", OUT, os.path.getsize(OUT), "bytes")
    print("preview", PREVIEW_DIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())