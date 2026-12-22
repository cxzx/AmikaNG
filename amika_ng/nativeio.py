"""Amika 自研文档解析 IO（0.29.0）：纯标准库替代 python-pptx / openpyxl / python-docx。

只读取 OOXML（ZIP + XML）里的可见文本、表格单元格与幻灯片文本：
  * DOCX：word/document.xml 段落与 w:t，保留表格内文本；
  * PPTX：ppt/slides/slideN.xml 中 a:t 文本，按页编号顺序输出；
  * XLSX：xl/sharedStrings.xml + xl/worksheets/sheetN.xml 单元格值，按工作表名输出。

边界：不做复杂样式/图表/批注/公式重算；公式取缓存值；加密/损坏/非 OOXML 文件会如实报错。
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NATIVEIO_VERSION = "0.29.0-nativeio"

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG_R = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class NativeIOError(Exception):
    pass


def _xml(zf: zipfile.ZipFile, name: str) -> ET.Element:
    try:
        return ET.fromstring(zf.read(name))
    except KeyError:
        raise NativeIOError(f"OOXML 缺少部件：{name}")
    except ET.ParseError as exc:
        raise NativeIOError(f"XML 解析失败 {name}: {exc}")


def extract_docx(path: str | Path) -> str:
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as zf:
            names = set(zf.namelist())
            main = "word/document.xml"
            if main not in names:
                cands = sorted(n for n in names if n.startswith("word/document") and n.endswith(".xml"))
                if not cands:
                    raise NativeIOError("DOCX 内未找到 word/document.xml")
                main = cands[0]
            root = _xml(zf, main)
    except zipfile.BadZipFile as exc:
        raise NativeIOError(f"不是有效 DOCX/ZIP：{exc}")
    parts: list[str] = []
    for para in root.iter(_W + "p"):
        buf: list[str] = []
        for node in para.iter():
            if node.tag == _W + "t" and node.text:
                buf.append(node.text)
            elif node.tag == _W + "tab":
                buf.append("\t")
            elif node.tag in (_W + "br", _W + "cr"):
                buf.append("\n")
        line = "".join(buf).strip()
        if line:
            parts.append(line)
    return "\n".join(parts)


def _slide_no(name: str) -> int:
    m = re.search(r"slide(\d+)\.xml$", name)
    return int(m.group(1)) if m else 10 ** 9


def extract_pptx(path: str | Path) -> str:
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as zf:
            names = [n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
            if not names:
                raise NativeIOError("PPTX 内未找到幻灯片 XML")
            parts: list[str] = []
            for idx, name in enumerate(sorted(names, key=_slide_no), 1):
                root = _xml(zf, name)
                lines: list[str] = []
                for para in root.iter(_A + "p"):
                    buf: list[str] = []
                    for node in para.iter():
                        if node.tag == _A + "t" and node.text:
                            buf.append(node.text)
                        elif node.tag == _A + "br":
                            buf.append("\n")
                    line = "".join(buf).strip()
                    if line:
                        lines.append(line)
                if lines:
                    parts.append(f"## 幻灯片 {idx}\n" + "\n".join(lines))
            return "\n".join(parts)
    except zipfile.BadZipFile as exc:
        raise NativeIOError(f"不是有效 PPTX/ZIP：{exc}")


def _shared_strings(zf: zipfile.ZipFile, names: set[str]) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    root = _xml(zf, "xl/sharedStrings.xml")
    out: list[str] = []
    for si in root.findall(_S + "si"):
        buf: list[str] = []
        for t in si.iter(_S + "t"):
            if t.text:
                buf.append(t.text)
        out.append("".join(buf))
    return out


def _sheet_map(zf: zipfile.ZipFile, names: set[str]) -> list[tuple[str, str]]:
    """返回 [(工作表名, zip 内 XML 路径)]，处理 workbook.xml.rels 的 Target 相对路径。"""
    sheets: list[tuple[str, str]] = []
    if "xl/workbook.xml" in names:
        wb = _xml(zf, "xl/workbook.xml")
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rroot = _xml(zf, "xl/_rels/workbook.xml.rels")
            for rel in rroot.findall(_PKG_R + "Relationship"):
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target") or ""
                if rid and target:
                    target = target.lstrip("/")
                    if not target.startswith("xl/"):
                        target = "xl/" + target
                    target = str(Path(target))
                    rels[rid] = target
        for idx, sh in enumerate(wb.iter(_S + "sheet"), 1):
            nm = sh.attrib.get("name") or f"Sheet{idx}"
            rid = sh.attrib.get(_R + "id") or ""
            path = rels.get(rid) or f"xl/worksheets/sheet{idx}.xml"
            if path in names:
                sheets.append((nm, path))
    if not sheets:
        for n in sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            m = re.search(r"sheet(\d+)", n)
            sheets.append((f"Sheet{m.group(1) if m else len(sheets) + 1}", n))
    return sheets


def _cell_value(cell: ET.Element, shared: list[str]) -> str:
    ctype = cell.attrib.get("t") or ""
    if ctype == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(_S + "t")).strip()
    v = cell.find(_S + "v")
    if v is None or v.text is None:
        return ""
    raw = v.text.strip()
    if ctype == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if ctype == "b":
        return "TRUE" if raw == "1" else "FALSE"
    return raw


def extract_xlsx(path: str | Path) -> str:
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as zf:
            names = set(zf.namelist())
            shared = _shared_strings(zf, names)
            parts: list[str] = []
            for sheet_name, sheet_path in _sheet_map(zf, names):
                root = _xml(zf, sheet_path)
                parts.append(f"## {sheet_name}")
                for row in root.iter(_S + "row"):
                    cells: list[str] = []
                    for c in row.findall(_S + "c"):
                        val = _cell_value(c, shared)
                        if val:
                            cells.append(val)
                    if cells:
                        parts.append("\t".join(cells))
            return "\n".join(parts)
    except zipfile.BadZipFile as exc:
        raise NativeIOError(f"不是有效 XLSX/ZIP：{exc}")


def extract_document(path: str | Path) -> str:
    """按后缀提取 DOCX/PPTX/XLSX 文本。"""
    p = Path(path)
    ext = p.suffix.lower()
    if not p.is_file():
        raise NativeIOError(f"文件不存在：{p}")
    if ext == ".docx":
        return extract_docx(p)
    if ext == ".pptx":
        return extract_pptx(p)
    if ext == ".xlsx":
        return extract_xlsx(p)
    raise NativeIOError(f"不支持的自研文档格式：{ext or '(无后缀)'}")


def can_extract(path: str | Path) -> bool:
    return Path(path).suffix.lower() in (".docx", ".pptx", ".xlsx")


def status() -> dict:
    return {
        "ok": True, "version": NATIVEIO_VERSION, "engine": "amika-native-ooxml",
        "formats": [".docx", ".pptx", ".xlsx"],
        "external_dependencies": [],
        "boundary": "纯标准库读取 OOXML 可见文本/表格/幻灯片；不解析复杂样式、图表、批注、公式重算和加密文档",
    }