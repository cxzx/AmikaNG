"""把 D:\\AmikaNG\\data\\refs\\baidu 下的 PDF 抽成纯文本，供人工研读（不解析代码文件）。

用法：python scripts\\extract_refs.py [目录]
输出：同目录 \_text\\<原名>.txt，并打印每份的字数与首行标题。
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    from pypdf import PdfReader
except Exception:  # noqa: BLE001
    print("缺 pypdf：python -m pip install pypdf")
    raise SystemExit(1)

DEFAULT = Path(r"D:\AmikaNG\data\refs\baidu")
SKIP_EXT = {".py", ".ipynb", ".zip", ".rar", ".7z", ".tar", ".gz", ".exe", ".dll"}


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    if not root.exists():
        print("目录不存在：", root)
        return 1
    outdir = root / "_text"
    outdir.mkdir(exist_ok=True)
    pdfs = [p for p in root.rglob("*") if p.suffix.lower() == ".pdf" and p.suffix.lower() not in SKIP_EXT]
    print(f"找到 {len(pdfs)} 个 PDF")
    for p in pdfs:
        dst = outdir / (p.stem + ".txt")
        if dst.exists() and dst.stat().st_size > 200:
            print(f"已有 {dst.name}")
            continue
        try:
            rd = PdfReader(str(p))
            parts = []
            for pg in rd.pages:
                try:
                    parts.append(pg.extract_text() or "")
                except Exception:  # noqa: BLE001
                    continue
            txt = "\n".join(parts).encode("utf-8", "replace").decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"读失败 {p.name}: {str(exc)[:60]}")
            continue
        dst.write_text(txt, encoding="utf-8")
        head = (txt.strip().splitlines() or [""])[0][:50]
        print(f"{p.name} → {len(txt)} 字 | {head}")
    print("完成 →", outdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())