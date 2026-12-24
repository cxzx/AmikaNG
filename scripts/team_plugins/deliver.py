"""交付物生成：Markdown → docx / xlsx。

团队此前只会写 .md，用户要文档就得人工转。python-docx / openpyxl 本机已装，
这里把 md 的标题、列表、表格、代码块映射成 Word 结构；表格数据另出 xlsx。
"""

from __future__ import annotations

import re
from pathlib import Path


def _rows_of_table(lines: list[str]) -> list[list[str]]:
    cells = []
    for ln in lines:
        if set(ln.strip()) <= set("|-: "):
            continue
        cells.append([c.strip() for c in ln.strip().strip("|").split("|")])
    return cells


def md_to_docx(md: str, out_path: str | Path) -> str:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(10.5)
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            j = i + 1
            buf = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            p = doc.add_paragraph()
            run = p.add_run("\n".join(buf))
            run.font.name = "Consolas"
            run.font.size = Pt(9)
            i = j + 1
            continue
        if s.startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            rows = _rows_of_table(block)
            if rows:
                width = max(len(r) for r in rows)
                tb = doc.add_table(rows=0, cols=width)
                tb.style = "Table Grid"
                for r in rows:
                    cs = tb.add_row().cells
                    for k in range(width):
                        cs[k].text = r[k] if k < len(r) else ""
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            doc.add_heading(m.group(2), level=min(len(m.group(1)), 4))
            i += 1
            continue
        if re.match(r"^[-*]\s+", s):
            doc.add_paragraph(re.sub(r"^[-*]\s+", "", s), style="List Bullet")
            i += 1
            continue
        if re.match(r"^\d+[.)]\s+", s):
            doc.add_paragraph(re.sub(r"^\d+[.)]\s+", "", s), style="List Number")
            i += 1
            continue
        if s:
            doc.add_paragraph(s)
        i += 1
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return f"### docx\n{len(lines)} 行 Markdown → {out}（{out.stat().st_size} 字节）"


def md_tables_to_xlsx(md: str, out_path: str | Path) -> str:
    """把 md 里所有表格各写一个 sheet。"""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    lines = md.splitlines()
    n = 0
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            rows = _rows_of_table(block)
            if rows:
                n += 1
                ws = wb.create_sheet(title=f"表{n}")
                for r in rows:
                    ws.append(r)
                continue
        i += 1
    if n == 0:
        raise ValueError("Markdown 里没有表格")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return f"### xlsx\n{n} 张表 → {out}（{out.stat().st_size} 字节）"