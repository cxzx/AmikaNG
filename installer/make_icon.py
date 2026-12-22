#!/usr/bin/env python3
"""生成 AmikaNG 安装程序 / 快捷方式图标（纯 Pillow 绘制，无外部素材）。"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def draw_icon(size: int = 256) -> Image.Image:
    scale = 4  # 超采样抗锯齿
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 圆角方形底：蓝紫渐变
    pad = int(s * 0.06)
    radius = int(s * 0.22)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=radius, fill=255)
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    c1 = (37, 99, 235)   # 蓝
    c2 = (124, 58, 237)  # 紫
    for y in range(s):
        t = y / max(1, s - 1)
        gd.line([(0, y), (s, y)], fill=(
            int(c1[0] + (c2[0] - c1[0]) * t),
            int(c1[1] + (c2[1] - c1[1]) * t),
            int(c1[2] + (c2[2] - c1[2]) * t),
            255,
        ))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)

    # 声波条（左右各 2 条）
    bar = int(s * 0.045)
    for i, h_frac in enumerate((0.16, 0.28)):
        h = int(s * h_frac)
        x = int(s * (0.16 + i * 0.085))
        d.rounded_rectangle([x, s // 2 - h // 2, x + bar, s // 2 + h // 2], radius=bar // 2, fill=(255, 255, 255, 200))
        x2 = int(s * (0.84 - i * 0.085)) - bar
        d.rounded_rectangle([x2, s // 2 - h // 2, x2 + bar, s // 2 + h // 2], radius=bar // 2, fill=(255, 255, 255, 200))

    # 中央字母 A
    font = None
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(s * 0.52))
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    text = "A"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((s - tw) / 2 - bbox[0], (s - th) / 2 - bbox[1] - int(s * 0.01)), text, font=font, fill=(255, 255, 255, 255))

    return img.resize((size, size), Image.LANCZOS)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "amika.ico"
    out.parent.mkdir(parents=True, exist_ok=True)
    base = draw_icon(256)
    base.save(out, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print(f"icon written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())