#!/usr/bin/env python3
"""生成 AmikaNG 安装程序 / 快捷方式图标：统一使用东方青龙（龙女）品牌 logo。"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "amika_ng" / "assets" / "branding" / "logo_square.png"


def draw_icon(size: int = 256) -> Image.Image:
    if not BRAND.is_file():
        raise FileNotFoundError(f"品牌 logo 不存在: {BRAND}")
    img = Image.open(BRAND).convert("RGBA")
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