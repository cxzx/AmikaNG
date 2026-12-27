"""把 PDF 抽成纯文本（超模学习资料用）。

用法：python scripts/pdf_to_text.py --pdf docs/study/从零开始写大模型.pdf --out docs/study/从零开始写大模型.txt
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pypdf import PdfReader


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-pages", type=int, default=0)
    a = ap.parse_args()

    src = Path(a.pdf)
    reader = PdfReader(str(src))
    n = len(reader.pages)
    limit = min(n, a.max_pages) if a.max_pages else n
    parts: list[str] = []
    empty = 0
    for i in range(limit):
        try:
            t = reader.pages[i].extract_text() or ""
        except Exception as e:  # noqa: BLE001
            t = ""
            print(f"[pdf] p{i + 1} 抽取失败 {e}", file=sys.stderr)
        t = t.strip()
        if not t:
            empty += 1
        parts.append(f"\n\n=== page {i + 1} ===\n{t}")
    text = "".join(parts)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"[pdf] pages={n} extracted={limit} empty={empty} chars={len(text)} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())