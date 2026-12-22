#!/usr/bin/env python3
"""纯 Python 标准库生成 MSIX/Store 所需 PNG 图标与磁贴（零依赖，可在 Linux/Windows/macOS 运行）。

用法：python make_assets.py <输出目录>
生成：StoreLogo.png(50x50) Square44x44Logo.png Square71x71Logo.png Square150x150Logo.png
      Square310x310Logo.png Wide310x150Logo.png SplashScreen.png(620x300)
设计：深蓝底 + 青绿龙鳍 + 金角 + 银发龙女头像（与 Linux 图标/跨平台窗口同款配色）。
"""
import os
import struct
import sys
import zlib

ASSETS = {
    "StoreLogo.png": (50, 50, "square"),
    "Square44x44Logo.png": (44, 44, "square"),
    "Square71x71Logo.png": (71, 71, "square"),
    "Square150x150Logo.png": (150, 150, "square"),
    "Square310x310Logo.png": (310, 310, "square"),
    "Wide310x150Logo.png": (310, 150, "wide"),
    "SplashScreen.png": (620, 300, "wide"),
}


def _write_png(path, w, h, rows):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def _in_poly(x, y, pts):
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _emblem(u, v):
    """设计坐标 (u,v) ∈ [0,256]² 上的龙女头像，返回 RGB 或 None。"""
    base = None
    dx, dy = u - 128, v - 128
    r2 = dx * dx + dy * dy
    if r2 <= 118 * 118:
        base = (29, 47, 74) if r2 <= 102 * 102 else (22, 35, 58)
    # 龙鳍耳（在头发后面，外侧露出）
    for sign in (-1, 1):
        pts = [(128 + sign * 66, 132), (128 + sign * 112, 106), (128 + sign * 96, 140),
               (128 + sign * 114, 166), (128 + sign * 74, 172)]
        if _in_poly(u, v, pts):
            base = (79, 209, 197) if v < 140 else (122, 215, 200)
            if v < 126:
                return (217, 255, 249)
            return base
    # 龙角（金色分叉，位于头发上层后方，角尖外露）
    for sign in (-1, 1):
        b = 128 + sign * 42
        pts = [(b, 104), (b + sign * 30, 26), (b + sign * 15, 22), (b + sign * 8, 54),
               (b + sign * 2, 34), (b - sign * 10, 80)]
        if _in_poly(u, v, pts):
            return (255, 215, 106) if v < 58 else (201, 150, 47)
    # 长发（大椭圆，位于脸后）
    if ((u - 128) / 94.0) ** 2 + ((v - 134) / 106.0) ** 2 <= 1.0:
        base = (159, 176, 204) if v > 196 else (215, 225, 242)
    # 刘海（锯齿状，盖住额头）
    zig = 120 + (16 if int((u - 64) // 20) % 2 == 0 else 0)
    if v < zig and ((u - 128) / 86.0) ** 2 + ((v - 100) / 72.0) ** 2 <= 1.0:
        return (215, 225, 242)
    # 脸
    if ((u - 128) / 70.0) ** 2 + ((v - 150) / 72.0) ** 2 <= 1.0:
        # 腮红
        for cx in (82, 174):
            if ((u - cx) / 15.0) ** 2 + ((v - 180) / 8.0) ** 2 <= 1.0:
                return (255, 154, 162)
        # 眼睛
        for cx in (100, 156):
            if ((u - cx) / 17.0) ** 2 + ((v - 150) / 15.0) ** 2 <= 1.0:
                if ((u - cx + 4) / 6.0) ** 2 + ((v - 147) / 6.0) ** 2 <= 1.0:
                    return (255, 255, 255)
                if ((u - cx) / 11.0) ** 2 + ((v - 150) / 11.0) ** 2 <= 1.0:
                    return (16, 32, 46)
                return (46, 196, 182)
        # 嘴（微笑弧）
        if ((u - 128) / 16.0) ** 2 + ((v - 190) / 9.0) ** 2 <= 1.0 and v > 188:
            return (178, 85, 91)
        return (255, 224, 207)
    # 肩膀 / 衣服下缘
    if v > 224 and abs(u - 128) < (v - 196) * 1.15:
        t = min(1.0, max(0.0, (v - 224) / 32.0))
        return _mix((27, 127, 138), (12, 74, 92), t)
    return base


def render(w, h, kind):
    rows = []
    bg1, bg2 = (22, 35, 58), (11, 18, 32)
    for y in range(h):
        row = bytearray()
        for x in range(w):
            # 背景对角渐变
            t = (x / max(1, w - 1) * 0.45 + y / max(1, h - 1) * 0.55)
            rgb = _mix(bg1, bg2, t)
            if kind == "wide":
                # 宽磁贴：中间徽标 + 两侧柔和圆环
                s = min(h * 0.80, w * 0.42)
                cx = w / 2.0
                cy = h / 2.0
                u = (x - cx) / s * 256.0 + 128.0
                v = (y - cy) / s * 256.0 + 128.0
                for rx, alpha in ((w * 0.34, 0.10), (w * 0.22, 0.08)):
                    if (x / max(1, w) - 0.5) ** 2 * 1.0 + (y / max(1, h) - 0.5) ** 2 <= (rx / w * 1.6) ** 2:
                        rgb = _mix(rgb, (79, 209, 197), alpha)
                # 用圆角方形底板承载徽标
                radius = s * 0.46
                mx = max(abs(x - cx) - (radius - 22), 0.0)
                my = max(abs(y - cy) - (radius - 22), 0.0)
                if abs(x - cx) <= radius and abs(y - cy) <= radius and mx * mx + my * my <= 22 * 22:
                    e = _emblem(u, v)
                    if e:
                        rgb = e
            else:
                u = x / max(1, w - 1) * 256.0
                v = y / max(1, h - 1) * 256.0
                e = _emblem(u, v)
                if e:
                    rgb = e
            row += bytes((rgb[0], rgb[1], rgb[2], 255))
        rows.append(row)
    return rows


def _rounded_mask(w, h, radius=26):
    mask = [[True] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            dx = max(radius - x, x - (w - 1 - radius), 0)
            dy = max(radius - y, y - (h - 1 - radius), 0)
            if dx * dx + dy * dy > radius * radius:
                mask[y][x] = False
    return mask


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    white = lambda w, h: bytes((255, 255, 255, 255)) * w
    for name, (w, h, kind) in ASSETS.items():
        rows = render(w, h, kind)
        _write_png(os.path.join(out_dir, name), w, h, rows)
        print("generated", os.path.join(out_dir, name), f"{w}x{h}")
    # 应用商店还需要 300x300 的 StoreLogo？MSIX 清单只用到上面 7 个；额外生成 300x300 便于商店资料
    rows = render(300, 300, "square")
    _write_png(os.path.join(out_dir, "StoreListing-300x300.png"), 300, 300, rows)
    print("generated StoreListing-300x300.png 300x300")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "Assets"))