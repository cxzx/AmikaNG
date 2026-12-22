"""自研内容生成器（0.15.0）：不依赖 Office 等外部软件，直接「自己生成」可交付的文件。

  * DOCX（Word）：纯标准库直写 OOXML（zip + document.xml/styles.xml），支持标题/段落/项目符号/编号/
    引用/代码块/表格/分页，Word / WPS / LibreOffice 可直接打开；
  * XLSX（Excel）：纯标准库直写 OOXML（inlineStr + 样式表 + 首行冻结 + 自动筛选 + 列宽/数字格式），
    Excel / WPS / openpyxl 可读；支持多工作表与 ``=SUM(...)`` 公式；
  * PPTX（PowerPoint）：纯标准库直写 OOXML（母版/版式/主题/幻灯片），16:9，每页标题 + 要点，PPT/WPS 可开；
  * SVG 图表：自研柱状图 / 条形图 / 折线图 / 饼图（纯字符串拼 SVG，零依赖）；
  * Markdown / HTML：同一套内容块导出为 .md 与独立可打开的 .html；
  * PDF：优先用 reportlab（缺了自动 pip 安装，``maker.pdf_auto_install``），嵌入系统中文字体；
  * 自然语言驱动 ``make_from_prompt``：调用大模型把「一句话需求」变成结构化 JSON（blocks/sheets/slides/
    chart），再交给上述生成器落盘；模型不可用或输出不合法时退化为直接把文本/Markdown 排版成文档。

内容块（blocks）是统一中间格式::

    {"type": "title", "text": "..."} / {"type": "heading", "level": 2, "text": "..."}
    {"type": "para", "text": "..."} / {"type": "bullets", "items": ["...", "..."]}
    {"type": "numbered", "items": [...]} / {"type": "quote", "text": "..."}
    {"type": "code", "text": "..."} / {"type": "table", "headers": [...], "rows": [[...]]}
    {"type": "pagebreak"}

配置段 ``maker``：``enabled`` / ``output_dir``（默认 output/maker，经磁盘守卫自动换盘）/ ``open_after`` /
``pdf_auto_install``。
"""
from __future__ import annotations

import html as _html
import json
import math
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Callable, Optional

DEFAULT_MAKER_CONFIG = {
    "enabled": True,
    "output_dir": "output/maker",
    "open_after": False,
    "pdf_auto_install": True,
    "max_blocks": 600,
}

KIND_ALIASES = {
    "docx": "docx", "word": "docx", "doc": "docx", "文档": "docx", "报告": "docx",
    "xlsx": "xlsx", "excel": "xlsx", "sheet": "xlsx", "spreadsheet": "xlsx", "表格": "xlsx",
    "pptx": "pptx", "ppt": "pptx", "slides": "pptx", "slide": "pptx", "幻灯片": "pptx", "演示": "pptx",
    "pdf": "pdf",
    "md": "md", "markdown": "md",
    "html": "html", "htm": "html",
    "svg": "svg", "chart": "svg", "图表": "svg",
}
EXTENSIONS = {"docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx", "pdf": ".pdf", "md": ".md", "html": ".html",
              "svg": ".svg"}
PALETTE = ["#2E75B6", "#ED7D31", "#70AD47", "#FFC000", "#7030A0", "#C00000", "#00B0F0", "#808080"]


class MakerError(Exception):
    """内容生成器错误。"""


def maker_cfg(config: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULT_MAKER_CONFIG)
    if isinstance(config, dict):
        part = config.get("maker")
        if isinstance(part, dict):
            cfg.update({k: v for k, v in part.items() if v is not None})
    return cfg


def normalize_kind(kind: str) -> str:
    k = str(kind or "").strip().lower().lstrip(".")
    if k in KIND_ALIASES:
        return KIND_ALIASES[k]
    raise MakerError(f"不支持的生成类型：{kind}（支持 docx/xlsx/pptx/pdf/md/html/svg）")


def output_dir(config: Optional[dict] = None, override: Optional[str | Path] = None,
               purpose: str = "maker") -> Path:
    cfg = maker_cfg(config)
    raw = override or cfg.get("output_dir") or "output/maker"
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        if isinstance(config, dict):
            try:
                from .config import resolve_config_path
                p = resolve_config_path(config, raw)
            except Exception:
                p = (Path.cwd() / p).resolve()
        else:
            p = (Path.cwd() / p).resolve()
    # 磁盘守卫：剩余空间不足自动换到其它盘
    if isinstance(config, dict):
        try:
            from . import storage
            res = storage.resolve_dir(config, p, purpose=purpose)
            if res.get("path"):
                p = Path(res["path"])
        except Exception:
            pass
    p.mkdir(parents=True, exist_ok=True)
    return p


def _slug(text: str, limit: int = 28) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(text or "")).strip()
    s = re.sub(r"\s+", "-", s)
    return (s[:limit].strip("-") or "amika")


# --------------------------------------------------------------------------- 基础工具
def _esc(s) -> str:
    return _html.escape(str(s if s is not None else ""), quote=True)


def _num(v, default=0.0):
    try:
        if isinstance(v, bool):
            return float(int(v))
        return float(v)
    except Exception:
        return default



# --------------------------------------------------------------------------- 内容块
def parse_markdown(text: str) -> list[dict]:
    """把 Markdown（标题/段落/列表/引用/代码块/表格）解析成内容块列表。"""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict] = []
    i, n = 0, len(lines)

    def flush_para(buf):
        if buf:
            blocks.append({"type": "para", "text": "\n".join(buf).strip()})
            buf.clear()

    para: list[str] = []
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_para(para)
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            blocks.append({"type": "code", "text": "\n".join(code)})
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_para(para)
            level = len(m.group(1))
            txt = re.sub(r"\s+#+\s*$", "", m.group(2)).strip()
            if level == 1:
                blocks.append({"type": "title", "text": txt})
            else:
                blocks.append({"type": "heading", "level": min(3, level - 1), "text": txt})
            i += 1
            continue
        if stripped.startswith("|") and stripped.endswith("|") and i + 1 < n and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            flush_para(para)
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows = []
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            blocks.append({"type": "table", "headers": headers, "rows": rows})
            continue
        if re.match(r"^[-*+]\s+", stripped):
            flush_para(para)
            items = []
            while i < n and re.match(r"^[-*+]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*+]\s+", "", lines[i].strip()))
                i += 1
            blocks.append({"type": "bullets", "items": items})
            continue
        if re.match(r"^\d+[.)]\s+", stripped):
            flush_para(para)
            items = []
            while i < n and re.match(r"^\d+[.)]\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+[.)]\s+", "", lines[i].strip()))
                i += 1
            blocks.append({"type": "numbered", "items": items})
            continue
        if stripped.startswith(">"):
            flush_para(para)
            q = []
            while i < n and lines[i].strip().startswith(">"):
                q.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            blocks.append({"type": "quote", "text": "\n".join(q)})
            continue
        if not stripped:
            flush_para(para)
            i += 1
            continue
        para.append(stripped)
        i += 1
    flush_para(para)
    return blocks


def normalize_blocks(blocks) -> list[dict]:
    """把 str / list 统一成规范内容块列表。"""
    if isinstance(blocks, str):
        blocks = parse_markdown(blocks)
    if not isinstance(blocks, list):
        raise MakerError("blocks 必须是列表或 Markdown 文本")
    out = []
    for b in blocks:
        if isinstance(b, str):
            if b.strip():
                out.append({"type": "para", "text": b.strip()})
            continue
        if not isinstance(b, dict):
            continue
        typ = str(b.get("type") or "para").lower()
        if typ in ("heading", "h"):
            out.append({"type": "heading", "level": max(1, min(3, int(_num(b.get("level"), 1)))), "text": str(b.get("text") or "")})
        elif typ in ("title", "h1"):
            out.append({"type": "title", "text": str(b.get("text") or "")})
        elif typ in ("para", "paragraph", "text", "p"):
            out.append({"type": "para", "text": str(b.get("text") or "")})
        elif typ in ("bullets", "bullet", "ul", "list"):
            items = b.get("items") if isinstance(b.get("items"), list) else [b.get("text") or ""]
            out.append({"type": "bullets", "items": [str(x) for x in items if str(x).strip()]})
        elif typ in ("numbered", "ol", "steps"):
            items = b.get("items") if isinstance(b.get("items"), list) else [b.get("text") or ""]
            out.append({"type": "numbered", "items": [str(x) for x in items if str(x).strip()]})
        elif typ in ("quote", "callout"):
            out.append({"type": "quote", "text": str(b.get("text") or "")})
        elif typ in ("code", "pre"):
            out.append({"type": "code", "text": str(b.get("text") or "")})
        elif typ in ("table", "grid"):
            headers = [str(x) for x in (b.get("headers") or b.get("columns") or [])]
            rows = [[str(c) for c in (r if isinstance(r, list) else [r])] for r in (b.get("rows") or [])]
            out.append({"type": "table", "headers": headers, "rows": rows})
        elif typ in ("pagebreak", "page_break", "page"):
            out.append({"type": "pagebreak"})
        elif typ in ("image", "img"):
            out.append({"type": "para", "text": f"[图片] {b.get('url') or b.get('path') or ''} {b.get('caption') or ''}".strip()})
        else:
            txt = b.get("text")
            if txt:
                out.append({"type": "para", "text": str(txt)})
    return out


# =========================================================================== DOCX
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx_runs(text: str) -> str:
    parts = str(text).split("\n")
    run = '<w:t xml:space="preserve">{}</w:t>'
    return "<w:r>" + ('<w:br/>'.join(run.format(_esc(p)) for p in parts)) + "</w:r>"


def _docx_para(text: str, style: Optional[str] = None, *, indent: int = 0, hanging: int = 0, bold: bool = False,
               size: Optional[int] = None, color: Optional[str] = None, font: Optional[str] = None,
               spacing_after: Optional[int] = None) -> str:
    ppr = []
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    if indent or hanging:
        ppr.append(f'<w:ind w:left="{indent}"' + (f' w:hanging="{hanging}"' if hanging else "") + "/>")
    if spacing_after is not None:
        ppr.append(f'<w:spacing w:after="{spacing_after}"/>')
    rpr = []
    if bold:
        rpr.append("<w:b/>")
    if size:
        rpr.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    if color:
        rpr.append(f'<w:color w:val="{color}"/>')
    if font:
        rpr.append(f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>')
    run = _docx_runs(text)
    if rpr:
        run = run.replace("<w:r>", "<w:r><w:rPr>" + "".join(rpr) + "</w:rPr>", 1)
    return "<w:p>" + ("<w:pPr>" + "".join(ppr) + "</w:pPr>" if ppr else "") + run + "</w:p>"


def _docx_table(headers: list, rows: list, cols: int, total_w: int = 9026) -> str:
    col_w = max(600, total_w // max(1, cols))
    grid = "".join(f'<w:gridCol w:w="{col_w}"/>' for _ in range(cols))
    borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>'
                      for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    xml = [f'<w:tbl><w:tblPr><w:tblW w:w="{col_w * cols}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders>'
           '<w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>'
           f'<w:tblGrid>{grid}</w:tblGrid>']

    def row(cells, header=False):
        xml.append("<w:tr>")
        for c in range(cols):
            txt = str(cells[c]) if c < len(cells) and cells[c] is not None else ""
            shade = '<w:shd w:val="clear" w:color="auto" w:fill="D9E2F3"/>' if header else ""
            para = _docx_para(txt, "TableText", bold=header, size=20)
            xml.append(f'<w:tc><w:tcPr><w:tcW w:w="{col_w}" w:type="dxa"/>{shade}</w:tcPr>{para}</w:tc>')
        xml.append("</w:tr>")

    if headers:
        row(headers, header=True)
    for r in rows:
        row(r)
    xml.append("</w:tbl>")
    return "".join(xml)


_DOCX_STYLES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles {_W}>
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="微软雅黑" w:cs="Calibri"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="140" w:line="320" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:jc w:val="center"/><w:spacing w:before="120" w:after="280"/></w:pPr><w:rPr><w:b/><w:color w:val="1F3864"/><w:sz w:val="52"/><w:szCs w:val="52"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="360" w:after="160"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="1F4E79"/><w:sz w:val="34"/><w:szCs w:val="34"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="280" w:after="120"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:color w:val="2E75B6"/><w:sz w:val="28"/><w:szCs w:val="28"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="220" w:after="100"/><w:outlineLvl w:val="2"/></w:pPr><w:rPr><w:b/><w:color w:val="404040"/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:left="420" w:right="420"/><w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="2E75B6"/></w:pBdr></w:pPr><w:rPr><w:i/><w:color w:val="595959"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Code"><w:name w:val="Code"/><w:basedOn w:val="Normal"/><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/><w:spacing w:after="60" w:line="240" w:lineRule="auto"/></w:pPr><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:eastAsia="微软雅黑"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="TableText"><w:name w:val="TableText"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="0" w:line="260" w:lineRule="auto"/></w:pPr><w:rPr><w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr></w:style>
</w:styles>'''


def write_docx(path, blocks, *, title: str = "", author: str = "AmikaNG") -> Path:
    """零依赖写出 DOCX。"""
    blocks = normalize_blocks(blocks)
    if not blocks:
        blocks = [{"type": "para", "text": ""}]
    body = []
    first_title = ""
    for b in blocks:
        t = b["type"]
        if t == "title":
            first_title = first_title or b.get("text", "")
            body.append(_docx_para(b.get("text", ""), "Title"))
        elif t == "heading":
            body.append(_docx_para(b.get("text", ""), f"Heading{b.get('level', 1)}"))
        elif t == "para":
            body.append(_docx_para(b.get("text", "")))
        elif t == "bullets":
            for it in b.get("items", []):
                body.append(_docx_para("• " + it, indent=420, hanging=240))
        elif t == "numbered":
            for i, it in enumerate(b.get("items", []), 1):
                body.append(_docx_para(f"{i}. " + it, indent=420, hanging=260))
        elif t == "quote":
            body.append(_docx_para(b.get("text", ""), "Quote"))
        elif t == "code":
            for line in str(b.get("text", "")).split("\n"):
                body.append(_docx_para(line, "Code", spacing_after=0))
        elif t == "table":
            headers = b.get("headers") or []
            rows = b.get("rows") or []
            cols = max([len(headers)] + [len(r) for r in rows] + [1])
            if headers or rows:
                body.append(_docx_table(headers, rows, cols))
                body.append(_docx_para("", spacing_after=60))
        elif t == "pagebreak":
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {_W}><w:body>'
                + "".join(body) + sect + "</w:body></w:document>")
    content_types = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>'''
    doc_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>'''
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    core = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_esc(title or first_title)}</dc:title><dc:creator>{_esc(author)}</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", _DOCX_STYLES)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
    return path


# =========================================================================== XLSX
def _col_letter(idx: int) -> str:
    """1 -> A, 27 -> AA。"""
    s = ""
    n = int(idx)
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _sheet_name(name: str, used: set, index: int) -> str:
    s = re.sub(r"[\[\]:*?/\\]", " ", str(name or "")).strip() or f"Sheet{index}"
    s = s[:31]
    base, k = s, 2
    while s.lower() in used:
        suffix = f"_{k}"
        s = base[: 31 - len(suffix)] + suffix
        k += 1
    used.add(s.lower())
    return s


_XLSX_STYLES = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/><family val="2"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border><border><left style="thin"><color rgb="FFBFBFBF"/></left><right style="thin"><color rgb="FFBFBFBF"/></right><top style="thin"><color rgb="FFBFBFBF"/></top><bottom style="thin"><color rgb="FFBFBFBF"/></bottom><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="5">
<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="4" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="3" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>'''


def _cell_xml(ref: str, value, style: int) -> str:
    if value is None or value == "":
        return f'<c r="{ref}" s="{style}"/>'
    if isinstance(value, bool):
        return f'<c r="{ref}" s="{style}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t>NaN</t></is></c>'
        if isinstance(value, int):
            return f'<c r="{ref}" s="3"><v>{value}</v></c>'
        return f'<c r="{ref}" s="2"><v>{value}</v></c>'
    s = str(value)
    if s.startswith("=") and len(s) > 1:
        return f'<c r="{ref}" s="{style}"><f>{_esc(s[1:])}</f></c>'
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{_esc(s)}</t></is></c>'


def write_xlsx(path, sheets, *, title: str = "", author: str = "AmikaNG") -> Path:
    """零依赖写出 XLSX。sheets: [{"name","columns":[...],"rows":[[...]]}]。"""
    if isinstance(sheets, dict):
        sheets = sheets.get("sheets") or [sheets]
    if not isinstance(sheets, list) or not sheets:
        raise MakerError("xlsx 需要至少一个工作表 sheets")
    norm = []
    used = set()
    for i, sh in enumerate(sheets, 1):
        if not isinstance(sh, dict):
            raise MakerError(f"第 {i} 个工作表格式错误")
        name = _sheet_name(sh.get("name") or f"Sheet{i}", used, i)
        cols = sh.get("columns") or []
        rows = []
        if cols and all(isinstance(c, str) for c in cols) and not sh.get("empty_header"):
            rows.append(list(cols))
            col_specs = [{"header": c} for c in cols]
        else:
            col_specs = cols
        for r in sh.get("rows") or []:
            if isinstance(r, dict):
                r = [r.get(k) for k in (sh.get("keys") or [])]
            if not isinstance(r, (list, tuple)):
                r = [r]
            rows.append(list(r))
        widths = []
        for idx, c in enumerate(col_specs):
            if isinstance(c, dict):
                widths.append(float(c.get("width") or 16))
            else:
                widths.append(16.0)
        ncol = max([len(col_specs)] + [len(r) for r in rows] + [1])
        while len(widths) < ncol:
            widths.append(14.0)
        norm.append({"name": name, "rows": rows, "widths": widths, "cols": ncol})

    def col_of(idx):
        return _col_letter(idx)

    sheet_xmls = []
    for sh in norm:
        rows, ncol = sh["rows"], sh["cols"]
        last_col = col_of(ncol)
        last_row = max(1, len(rows))
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               f'<dimension ref="A1:{last_col}{last_row}"/>'
               '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
               '</sheetView></sheetViews><sheetFormatPr defaultRowHeight="16"/>']
        out.append("<cols>" + "".join(
            f'<col min="{i}" max="{i}" width="{w:.1f}" customWidth="1"/>' for i, w in enumerate(sh["widths"], 1)) + "</cols>")
        out.append("<sheetData>")
        for ri, row in enumerate(rows, 1):
            style_row = 1 if ri == 1 else 0
            cells = []
            for ci in range(1, ncol + 1):
                val = row[ci - 1] if ci - 1 < len(row) else None
                ref = f"{col_of(ci)}{ri}"
                if ri == 1:
                    cells.append(_cell_xml(ref, val, style_row))
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    cells.append(_cell_xml(ref, val, 0))
                else:
                    cells.append(_cell_xml(ref, val, 0))
            out.append(f'<row r="{ri}">' + "".join(cells) + "</row>")
        out.append("</sheetData>")
        if rows:
            out.append(f'<autoFilter ref="A1:{last_col}{len(rows)}"/>')
        out.append("</worksheet>")
        sheet_xmls.append("".join(out))

    n = len(norm)
    sheets_xml = "".join(
        f'<sheet name="{_esc(sh["name"])}" sheetId="{i}" r:id="rId{i}"/>' for i, sh in enumerate(norm, 1))
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheets>{sheets_xml}</sheets></workbook>')
    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                         for i in range(1, n + 1))
               + f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
               '</Relationships>')
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, n + 1))
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                     '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                     '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                     + overrides + '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 '</Relationships>')
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_esc(title or norm[0]["name"])}</dc:title><dc:creator>{_esc(author)}</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/styles.xml", _XLSX_STYLES)
        for i, sx in enumerate(sheet_xmls, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sx)
    return path


# =========================================================================== PPTX
_NS_P = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
         'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
_SLIDE_W, _SLIDE_H = 12192000, 6858000

_PPTX_THEME = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Amika Theme">
<a:themeElements>
<a:clrScheme name="Amika"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:srgbClr val="1F3864"/></a:dk2><a:lt2><a:srgbClr val="EEF3F8"/></a:lt2><a:accent1><a:srgbClr val="2E75B6"/></a:accent1><a:accent2><a:srgbClr val="ED7D31"/></a:accent2><a:accent3><a:srgbClr val="70AD47"/></a:accent3><a:accent4><a:srgbClr val="FFC000"/></a:accent4><a:accent5><a:srgbClr val="7030A0"/></a:accent5><a:accent6><a:srgbClr val="00B0F0"/></a:accent6><a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink></a:clrScheme>
<a:fontScheme name="Amika"><a:majorFont><a:latin typeface="Calibri"/><a:ea typeface="微软雅黑"/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/><a:ea typeface="微软雅黑"/><a:cs typeface=""/></a:minorFont></a:fontScheme>
<a:fmtScheme name="Amika"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>
<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="38100"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>
<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>
<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>
</a:themeElements></a:theme>'''


def _sp_tree_open() -> str:
    return ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>')


def _pptx_rect(sid: int, name: str, x: int, y: int, cx: int, cy: int, fill: str) -> str:
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{_esc(name)}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="{fill}"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>')


def _pptx_textbox(sid: int, name: str, x: int, y: int, cx: int, cy: int, paragraphs: list[str], *,
                  size: int = 2000, color: str = "262626", bold: bool = False, bullet: bool = False,
                  align: str = "l", font: str = "微软雅黑", anchor: str = "t") -> str:
    paras = []
    for text in paragraphs:
        ppr = f'<a:pPr algn="{align}"'
        if bullet:
            ppr += ' marL="342900" indent="-342900"'
        ppr += '><a:lnSpc><a:spcPct val="115000"/></a:lnSpc><a:spcBef><a:spcPts val="500"/></a:spcBef>'
        if bullet:
            ppr += f'<a:buClr><a:srgbClr val="2E75B6"/></a:buClr><a:buFont typeface="Arial"/><a:buChar char="•"/>'
        else:
            ppr += '<a:buNone/>'
        ppr += "</a:pPr>"
        runs = []
        for j, line in enumerate(str(text).split("\n")):
            if j:
                runs.append("<a:br/>")
            runs.append(f'<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="{size}" b="{1 if bold else 0}" dirty="0">'
                        f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
                        f'<a:latin typeface="{font}"/><a:ea typeface="{font}"/></a:rPr><a:t>{_esc(line)}</a:t></a:r>')
        paras.append(f"<a:p>{ppr}{''.join(runs)}</a:p>")
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{_esc(name)}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
            '<p:txBody><a:bodyPr wrap="square" lIns="91440" tIns="45720" rIns="91440" bIns="45720" anchor="'
            + anchor + '"><a:normAutofit/></a:bodyPr><a:lstStyle/>' + "".join(paras) + "</p:txBody></p:sp>")


def _pptx_slide_xml(slide: dict, index: int, total: int) -> str:
    title = str(slide.get("title") or "").strip()
    bullets = slide.get("bullets") or slide.get("points") or []
    if isinstance(bullets, str):
        bullets = [b.strip() for b in bullets.split("\n") if b.strip()]
    bullets = [str(b) for b in bullets if str(b).strip()]
    shapes = [_pptx_rect(2, "AccentBar", 0, 0, _SLIDE_W, 152400, "1F4E79"),
              _pptx_rect(3, "TitleRule", 609600, 1470000, _SLIDE_W - 1219200, 38100, "2E75B6")]
    shapes.append(_pptx_textbox(4, "Title", 609600, 420000, _SLIDE_W - 1219200, 980000, [title], size=3200,
                                color="1F3864", bold=True))
    if bullets:
        if len(bullets) > 7:
            size = max(1300, 2100 - (len(bullets) - 7) * 90)
        else:
            size = 2100
        shapes.append(_pptx_textbox(5, "Body", 685800, 1680000, _SLIDE_W - 1371600, 4600000, bullets, size=size,
                                    color="262626", bullet=True))
    shapes.append(_pptx_textbox(6, "Footer", 609600, _SLIDE_H - 480000, _SLIDE_W - 1219200, 320000,
                                [f"AmikaNG  ·  {index} / {total}"], size=1100, color="8C8C8C", align="r"))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<p:sld {_NS_P}><p:cSld><p:spTree>{_sp_tree_open()}{"".join(shapes)}</p:spTree></p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def write_pptx(path, slides, *, title: str = "", author: str = "AmikaNG") -> Path:
    """零依赖写出 PPTX（16:9，标题 + 要点）。"""
    if isinstance(slides, dict):
        title = title or str(slides.get("title") or "")
        slides = slides.get("slides") or []
    if not isinstance(slides, list) or not slides:
        raise MakerError("pptx 需要至少一页 slides")
    norm = []
    for s in slides:
        if isinstance(s, str):
            norm.append({"title": s, "bullets": []})
        elif isinstance(s, dict):
            norm.append(s)
    if not norm:
        raise MakerError("pptx 没有任何有效幻灯片")
    n = len(norm)
    slide_entries = []
    for i, s in enumerate(norm, 1):
        slide_entries.append((_pptx_slide_xml(s, i, n),
                              '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                              '</Relationships>'))
    sld_ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{i + 1}"/>' for i in range(1, n + 1))
    presentation = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                    f'<p:presentation {_NS_P}>'
                    '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                    f'<p:sldIdLst>{sld_ids}</p:sldIdLst>'
                    f'<p:sldSz cx="{_SLIDE_W}" cy="{_SLIDE_H}"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
    pres_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
                 + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
                           for i in range(1, n + 1))
                 + '</Relationships>')
    master = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
              f'<p:sldMaster {_NS_P}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
              f'<p:spTree>{_sp_tree_open()}</p:spTree></p:cSld>'
              '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" '
              'accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
              '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>')
    master_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                   '</Relationships>')
    layout = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
              f'<p:sldLayout {_NS_P} type="blank" preserve="1"><p:cSld name="Blank"><p:spTree>{_sp_tree_open()}</p:spTree></p:cSld>'
              '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>')
    layout_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
                   '</Relationships>')
    overrides = "".join(
        f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        for i in range(1, n + 1))
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
                     '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
                     '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
                     '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
                     '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
                     + overrides + '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 '</Relationships>')
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_esc(title or str(norm[0].get("title") or ""))}</dc:title><dc:creator>{_esc(author)}</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("ppt/presentation.xml", presentation)
        z.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        z.writestr("ppt/slideMasters/slideMaster1.xml", master)
        z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels)
        z.writestr("ppt/slideLayouts/slideLayout1.xml", layout)
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", layout_rels)
        z.writestr("ppt/theme/theme1.xml", _PPTX_THEME)
        for i, (sx, srel) in enumerate(slide_entries, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", sx)
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", srel)
    return path


# =========================================================================== Markdown / HTML
def blocks_to_markdown(blocks) -> str:
    blocks = normalize_blocks(blocks)
    out = []
    for b in blocks:
        t = b["type"]
        if t == "title":
            out.append(f"# {b.get('text', '')}\n")
        elif t == "heading":
            out.append(f"{'#' * (b.get('level', 1) + 1)} {b.get('text', '')}\n")
        elif t == "para":
            out.append(f"{b.get('text', '')}\n")
        elif t == "bullets":
            out.append("\n".join(f"- {x}" for x in b.get("items", [])) + "\n")
        elif t == "numbered":
            out.append("\n".join(f"{i}. {x}" for i, x in enumerate(b.get("items", []), 1)) + "\n")
        elif t == "quote":
            out.append("\n".join("> " + line for line in str(b.get("text", "")).split("\n")) + "\n")
        elif t == "code":
            out.append("```\n" + str(b.get("text", "")) + "\n```\n")
        elif t == "table":
            headers = b.get("headers") or []
            rows = b.get("rows") or []
            cols = max([len(headers)] + [len(r) for r in rows] + [1])
            headers = headers + [""] * (cols - len(headers))
            out.append("| " + " | ".join(str(h).replace("|", "\\|") for h in headers) + " |")
            out.append("|" + "|".join(["---"] * cols) + "|")
            for r in rows:
                r = list(r) + [""] * (cols - len(r))
                out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
            out.append("")
        elif t == "pagebreak":
            out.append("\n---\n")
    return "\n".join(out).strip() + "\n"


def write_markdown(path, blocks, *, title: str = "") -> Path:
    md = blocks_to_markdown(blocks)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(md, encoding="utf-8")
    return path


_HTML_CSS = """body{margin:0;background:#f3f5f8;color:#222;font-family:'Microsoft YaHei','PingFang SC',Segoe UI,sans-serif;line-height:1.75}
main{max-width:860px;margin:32px auto;background:#fff;padding:48px 56px;border-radius:12px;box-shadow:0 4px 24px rgba(0,0,0,.08)}
h1{color:#1f3864;border-bottom:4px solid #2e75b6;padding-bottom:14px;font-size:32px}
h2{color:#1f4e79;margin-top:34px;font-size:24px}h3{color:#404040;font-size:19px}
p{margin:12px 0}ul,ol{padding-left:26px}li{margin:6px 0}
blockquote{margin:16px 0;padding:10px 18px;border-left:5px solid #2e75b6;background:#eef4fb;color:#555}
pre{background:#f5f7fa;border:1px solid #e2e8f0;border-radius:8px;padding:14px 16px;overflow:auto;font-family:Consolas,monospace;font-size:13.5px}
table{border-collapse:collapse;width:100%;margin:16px 0;font-size:14px}
th{background:#1f4e79;color:#fff;padding:9px 12px;text-align:left}
td{border:1px solid #d9e2ec;padding:8px 12px}tr:nth-child(even) td{background:#f7fafc}
hr{border:none;border-top:1px solid #ddd;margin:28px 0}
footer{max-width:860px;margin:0 auto 28px;color:#8a94a6;font-size:12px;text-align:center}
@media print{body{background:#fff}main{box-shadow:none;margin:0;max-width:none}}"""


def blocks_to_html(blocks, *, title: str = "") -> str:
    blocks = normalize_blocks(blocks)
    parts = []
    doc_title = title
    for b in blocks:
        t = b["type"]
        if t == "title":
            doc_title = doc_title or b.get("text", "")
            parts.append(f"<h1>{_esc(b.get('text'))}</h1>")
        elif t == "heading":
            lvl = b.get("level", 1) + 1
            parts.append(f"<h{lvl}>{_esc(b.get('text'))}</h{lvl}>")
        elif t == "para":
            parts.append("<p>" + _esc(b.get("text")).replace("\n", "<br>") + "</p>")
        elif t == "bullets":
            parts.append("<ul>" + "".join(f"<li>{_esc(x)}</li>" for x in b.get("items", [])) + "</ul>")
        elif t == "numbered":
            parts.append("<ol>" + "".join(f"<li>{_esc(x)}</li>" for x in b.get("items", [])) + "</ol>")
        elif t == "quote":
            parts.append("<blockquote>" + _esc(b.get("text")).replace("\n", "<br>") + "</blockquote>")
        elif t == "code":
            parts.append(f"<pre><code>{_esc(b.get('text'))}</code></pre>")
        elif t == "table":
            headers = b.get("headers") or []
            rows = b.get("rows") or []
            cols = max([len(headers)] + [len(r) for r in rows] + [1])
            head = "".join(f"<th>{_esc(headers[i] if i < len(headers) else '')}</th>" for i in range(cols))
            body_rows = "".join(
                "<tr>" + "".join(f"<td>{_esc(r[i] if i < len(r) else '')}</td>" for i in range(cols)) + "</tr>"
                for r in rows)
            parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table>")
        elif t == "pagebreak":
            parts.append("<hr>")
    return ("<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{_esc(doc_title or 'AmikaNG 文档')}</title><style>{_HTML_CSS}</style></head>"
            f"<body><main>{''.join(parts)}</main><footer>由 AmikaNG 自研内容生成器生成</footer></body></html>")


def write_html(path, blocks, *, title: str = "") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(blocks_to_html(blocks, title=title), encoding="utf-8")
    return path


# =========================================================================== SVG 图表
def _nice_range(vmax: float, ticks: int = 5):
    if vmax <= 0:
        return 0.0, 1.0, 0.2
    raw = vmax / ticks
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if step >= raw:
            break
    top = math.ceil(vmax / step) * step
    return 0.0, top, step


def _fmt_num(v: float, unit: str = "") -> str:
    if abs(v) >= 1e8:
        s = f"{v / 1e8:.2f}亿"
    elif abs(v) >= 1e4:
        s = f"{v / 1e4:.2f}万"
    elif abs(v - round(v)) > 1e-9:
        s = f"{v:.2f}"
    else:
        s = f"{int(round(v))}"
    return s + unit


def chart_svg(spec: dict) -> str:
    """根据图表描述生成 SVG 字符串（bar / hbar / line / pie）。"""
    typ = str(spec.get("type") or "bar").lower()
    if typ in ("柱状图", "柱形图"):
        typ = "bar"
    elif typ in ("条形图",):
        typ = "hbar"
    elif typ in ("折线图",):
        typ = "line"
    elif typ in ("饼图",):
        typ = "pie"
    width = int(_num(spec.get("width"), 860))
    height = int(_num(spec.get("height"), 500))
    width = max(320, min(2400, width))
    height = max(240, min(1800, height))
    title = str(spec.get("title") or "")
    unit = str(spec.get("unit") or "")
    labels = [str(x) for x in (spec.get("labels") or [])]
    series = spec.get("series") or []
    if isinstance(series, dict):
        series = [series]
    if not series and spec.get("values"):
        series = [{"name": title or "数值", "values": spec.get("values")}]
    series = [{"name": str(s.get("name") or f"系列{i + 1}"), "values": [_num(v) for v in (s.get("values") or [])]}
              for i, s in enumerate(series) if isinstance(s, dict)]
    if not labels and series:
        labels = [str(i + 1) for i in range(len(series[0]["values"]))]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
             'font-family="Microsoft YaHei, PingFang SC, Segoe UI, sans-serif">',
             f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>']
    if title:
        parts.append(f'<text x="{width / 2:.1f}" y="36" text-anchor="middle" font-size="22" font-weight="bold" fill="#1f3864">{_esc(title)}</text>')
    if typ == "pie":
        vals = series[0]["values"] if series else []
        pairs = [(labels[i] if i < len(labels) else str(i + 1), max(0.0, vals[i] if i < len(vals) else 0.0))
                 for i in range(max(len(labels), len(vals)))]
        pairs = [(l, v) for l, v in pairs if v > 0]
        total = sum(v for _, v in pairs)
        if total <= 0:
            parts.append(f'<text x="{width / 2}" y="{height / 2}" text-anchor="middle" font-size="16" fill="#888">无数据</text>')
        else:
            cx = width * 0.36
            cy = height * 0.54 + (12 if title else 0)
            r = min(width * 0.26, height * 0.34)
            angle = -math.pi / 2
            for i, (lab, v) in enumerate(pairs):
                frac = v / total
                a2 = angle + frac * 2 * math.pi
                large = 1 if frac > 0.5 else 0
                x1, y1 = cx + r * math.cos(angle), cy + r * math.sin(angle)
                x2, y2 = cx + r * math.cos(a2), cy + r * math.sin(a2)
                if frac >= 0.9999:
                    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{PALETTE[i % len(PALETTE)]}"/>')
                else:
                    parts.append(f'<path d="M {cx:.1f} {cy:.1f} L {x1:.1f} {y1:.1f} A {r:.1f} {r:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z" '
                                 f'fill="{PALETTE[i % len(PALETTE)]}" stroke="#fff" stroke-width="1.5"/>')
                mid = (angle + a2) / 2
                if frac > 0.04:
                    tx, ty = cx + r * 0.66 * math.cos(mid), cy + r * 0.66 * math.sin(mid)
                    parts.append(f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="middle" font-size="13" fill="#fff" font-weight="bold">{frac * 100:.1f}%</text>')
                angle = a2
            lx = width * 0.68
            ly = (height * 0.54 + (12 if title else 0)) - min(len(pairs), 10) * 12
            for i, (lab, v) in enumerate(pairs[:12]):
                y = ly + i * 26
                parts.append(f'<rect x="{lx:.1f}" y="{y - 12:.1f}" width="14" height="14" fill="{PALETTE[i % len(PALETTE)]}" rx="2"/>')
                parts.append(f'<text x="{lx + 22:.1f}" y="{y:.1f}" font-size="14" fill="#333">{_esc(lab)}  {_fmt_num(v, unit)}（{v / total * 100:.1f}%）</text>')
    elif typ == "hbar":
        s0 = series[0]["values"] if series else []
        items = [(labels[i] if i < len(labels) else str(i + 1), s0[i] if i < len(s0) else 0.0)
                 for i in range(max(len(labels), len(s0)))]
        if items:
            left, right, top, bottom = 120, 70, 74, 40
            plot_w = width - left - right
            plot_h = height - top - bottom
            vmax = max([v for _, v in items] + [0.0])
            row_h = plot_h / max(1, len(items))
            bar_h = min(34.0, row_h * 0.62)
            for i, (lab, v) in enumerate(items):
                y = top + i * row_h + (row_h - bar_h) / 2
                w = max(0.0, v / vmax * plot_w) if vmax > 0 else 0
                parts.append(f'<text x="{left - 10}" y="{y + bar_h * 0.72:.1f}" text-anchor="end" font-size="14" fill="#333">{_esc(lab)}</text>')
                parts.append(f'<rect x="{left}" y="{y:.1f}" width="{plot_w}" height="{bar_h:.1f}" fill="#eef2f7" rx="4"/>')
                parts.append(f'<rect x="{left}" y="{y:.1f}" width="{w:.1f}" height="{bar_h:.1f}" fill="{PALETTE[0]}" rx="4"/>')
                parts.append(f'<text x="{left + w + 8:.1f}" y="{y + bar_h * 0.72:.1f}" font-size="13" fill="#1f3864">{_fmt_num(v, unit)}</text>')
            parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{height - bottom}" stroke="#bfbfbf"/>')
    else:
        # bar / line 共用坐标系
        n = max([len(labels)] + [len(s["values"]) for s in series] + [1])
        all_vals = [v for s in series for v in s["values"]]
        vmax = max(all_vals + [0.0])
        vmin = min(all_vals + [0.0])
        left, right, top = 78, 30, 78 if title else 46
        legend = len(series) > 1 or (series and series[0]["name"] not in ("", "数值"))
        bottom = 76 if legend else 52
        plot_w, plot_h = width - left - right, height - top - bottom
        _, top_v, step = _nice_range(vmax if vmax > 0 else 1.0)
        lo = 0.0
        if vmin < 0:
            lo = -_nice_range(-vmin)[1]
        span = top_v - lo if top_v > lo else 1.0

        def y_of(v):
            return top + (top_v - v) / span * plot_h

        # 网格与刻度
        t = lo
        while t <= top_v + 1e-9:
            y = y_of(t)
            parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" stroke="#e6ebf2"/>')
            parts.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="12" fill="#666">{_fmt_num(t)}</text>')
            t += step
        zero_y = y_of(0)
        parts.append(f'<line x1="{left}" y1="{zero_y:.1f}" x2="{left + plot_w}" y2="{zero_y:.1f}" stroke="#9aa5b1"/>')
        slot = plot_w / max(1, n)
        for i in range(n):
            cx = left + slot * (i + 0.5)
            parts.append(f'<text x="{cx:.1f}" y="{height - bottom + 22}" text-anchor="middle" font-size="13" fill="#333">{_esc(labels[i] if i < len(labels) else str(i + 1))}</text>')
        if typ == "line":
            for si, s in enumerate(series):
                color = PALETTE[si % len(PALETTE)]
                pts = []
                for i, v in enumerate(s["values"]):
                    cx = left + slot * (i + 0.5)
                    pts.append((cx, y_of(v)))
                if len(pts) >= 2:
                    parts.append('<polyline fill="none" stroke="%s" stroke-width="3" points="%s"/>' % (
                        color, " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)))
                for (x, y), v in zip(pts, s["values"]):
                    parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#fff" stroke="{color}" stroke-width="2.5"/>')
                    parts.append(f'<text x="{x:.1f}" y="{y - 10:.1f}" text-anchor="middle" font-size="12" fill="#333">{_fmt_num(v, unit)}</text>')
        else:
            ns = max(1, len(series))
            group_w = slot * 0.7
            bar_w = group_w / ns
            for si, s in enumerate(series):
                color = PALETTE[si % len(PALETTE)]
                for i, v in enumerate(s["values"]):
                    cx = left + slot * (i + 0.5) - group_w / 2 + si * bar_w
                    y0, y1 = y_of(0), y_of(v)
                    top_y, h = min(y0, y1), abs(y1 - y0)
                    parts.append(f'<rect x="{cx + 1:.1f}" y="{top_y:.1f}" width="{max(1.0, bar_w - 2):.1f}" height="{max(0.0, h):.1f}" fill="{color}" rx="3"/>')
                    parts.append(f'<text x="{cx + bar_w / 2:.1f}" y="{top_y - 6:.1f}" text-anchor="middle" font-size="12" fill="#333">{_fmt_num(v, unit)}</text>')
        if legend:
            total_w = 0
            entries = []
            for si, s in enumerate(series):
                tw = 26 + len(s["name"]) * 13 + 24
                entries.append((si, s["name"], tw))
                total_w += tw
            lx = left + max(0.0, (plot_w - total_w) / 2)
            ly = height - 14
            for si, name, tw in entries:
                parts.append(f'<rect x="{lx:.1f}" y="{ly - 11}" width="14" height="12" fill="{PALETTE[si % len(PALETTE)]}" rx="2"/>')
                parts.append(f'<text x="{lx + 20:.1f}" y="{ly}" font-size="13" fill="#333">{_esc(name)}</text>')
                lx += tw
    parts.append("</svg>")
    return "".join(parts)


def write_chart_svg(path, spec: dict) -> Path:
    svg = chart_svg(spec)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, encoding="utf-8")
    return path


# =========================================================================== PDF
def _ensure_reportlab(auto_install: bool = True, log: Optional[Callable[[str], None]] = None):
    try:
        import reportlab  # noqa: F401
        return True
    except Exception:
        pass
    if not auto_install:
        return False
    try:
        from . import bootstrap
        if log:
            log("[maker] 生成 PDF 需要 reportlab，正在自动安装…")
        res = bootstrap.pip_install(["reportlab"])
        if isinstance(res, dict) and res.get("ok") is False:
            return False
        import importlib
        importlib.invalidate_caches()
        import reportlab  # noqa: F401
        return True
    except Exception:
        return False


_CJK_FONT_CACHE: dict = {}


def _register_cjk_font() -> Optional[str]:
    if _CJK_FONT_CACHE:
        return _CJK_FONT_CACHE.get("name")
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    candidates = [
        r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\Deng.ttf", r"C:\Windows\Fonts\msyhbd.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            pdfmetrics.registerFont(TTFont("AmikaCJK", path, subfontIndex=0))
            _CJK_FONT_CACHE["name"] = "AmikaCJK"
            return "AmikaCJK"
        except Exception:
            try:
                pdfmetrics.registerFont(TTFont("AmikaCJK", path))
                _CJK_FONT_CACHE["name"] = "AmikaCJK"
                return "AmikaCJK"
            except Exception:
                continue
    _CJK_FONT_CACHE["name"] = None
    return None


def _pdf_para_markup(text: str) -> str:
    return _esc(text).replace("\n", "<br/>")


def write_pdf(path, blocks, *, title: str = "", author: str = "AmikaNG", config: Optional[dict] = None,
              log: Optional[Callable[[str], None]] = None) -> Path:
    """写出 PDF（reportlab + 系统中文字体；缺 reportlab 时按配置自动 pip 安装）。"""
    blocks = normalize_blocks(blocks)
    cfg = maker_cfg(config)
    if not _ensure_reportlab(bool(cfg.get("pdf_auto_install", True)), log):
        raise MakerError("生成 PDF 需要 reportlab（自动安装失败或已禁用）。可改用 amika-ng make docx/html，"
                         "或手动执行：pip install reportlab")
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font = _register_cjk_font() or "Helvetica"
    base = dict(fontName=font, wordWrap="CJK", leading=17, fontSize=10.5, textColor=colors.HexColor("#222222"))
    st_title = ParagraphStyle("Title", fontName=font, fontSize=22, leading=30, alignment=1, spaceAfter=14,
                              textColor=colors.HexColor("#1F3864"), wordWrap="CJK")
    st_h = {1: ParagraphStyle("H1", fontName=font, fontSize=16, leading=23, spaceBefore=12, spaceAfter=6,
                              textColor=colors.HexColor("#1F4E79"), wordWrap="CJK"),
            2: ParagraphStyle("H2", fontName=font, fontSize=13.5, leading=20, spaceBefore=10, spaceAfter=5,
                              textColor=colors.HexColor("#2E75B6"), wordWrap="CJK"),
            3: ParagraphStyle("H3", fontName=font, fontSize=12, leading=18, spaceBefore=8, spaceAfter=4,
                              textColor=colors.HexColor("#404040"), wordWrap="CJK")}
    st_body = ParagraphStyle("Body", spaceAfter=6, **base)
    st_bullet = ParagraphStyle("Bullet", leftIndent=16, firstLineIndent=-10, spaceAfter=3, **base)
    st_quote = ParagraphStyle("Quote", leftIndent=16, textColor=colors.HexColor("#595959"), spaceBefore=4, spaceAfter=8,
                              fontName=font, fontSize=10, leading=16, wordWrap="CJK")
    st_code = ParagraphStyle("Code", fontName=font, fontSize=8.8, leading=12.5, backColor=colors.HexColor("#F2F2F2"),
                             leftIndent=8, rightIndent=8, spaceBefore=4, spaceAfter=8, wordWrap="CJK")
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm, title=title or "AmikaNG 文档", author=author)
    story = []
    if title and not any(b["type"] == "title" for b in blocks):
        story.append(Paragraph(_esc(title), st_title))
    for b in blocks:
        t = b["type"]
        if t == "title":
            story.append(Paragraph(_esc(b.get("text", "")), st_title))
        elif t == "heading":
            story.append(Paragraph(_esc(b.get("text", "")), st_h[b.get("level", 1)]))
        elif t == "para":
            story.append(Paragraph(_pdf_para_markup(b.get("text", "")), st_body))
        elif t == "bullets":
            for it in b.get("items", []):
                story.append(Paragraph("• " + _pdf_para_markup(it), st_bullet))
        elif t == "numbered":
            for i, it in enumerate(b.get("items", []), 1):
                story.append(Paragraph(f"{i}. " + _pdf_para_markup(it), st_bullet))
        elif t == "quote":
            story.append(Paragraph(_pdf_para_markup(b.get("text", "")), st_quote))
        elif t == "code":
            code = _esc(b.get("text", "")).replace("\n", "<br/>").replace(" ", "&nbsp;")
            story.append(Paragraph(code, st_code))
        elif t == "table":
            headers = [str(h) for h in (b.get("headers") or [])]
            rows = [[str(c) for c in r] for r in (b.get("rows") or [])]
            cols = max([len(headers)] + [len(r) for r in rows] + [1])
            data = []
            if headers:
                data.append([Paragraph("<b>" + _esc(headers[i] if i < len(headers) else "") + "</b>", st_body) for i in range(cols)])
            for r in rows:
                data.append([Paragraph(_esc(r[i] if i < len(r) else ""), st_body) for i in range(cols)])
            if data:
                avail = A4[0] - 40 * mm
                tbl = Table(data, colWidths=[avail / cols] * cols, repeatRows=1 if headers else 0)
                style = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#BFBFBF")),
                         ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                         ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
                if headers:
                    style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E2F3")))
                tbl.setStyle(TableStyle(style))
                story.append(tbl)
                story.append(Spacer(1, 6))
        elif t == "pagebreak":
            story.append(PageBreak())
    if not story:
        story.append(Paragraph("（空文档）", st_body))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.build(story)
    return path


# =========================================================================== 大模型生成
def _chat_text(res) -> str:
    if res is None:
        return ""
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        if "content" in res:
            return str(res.get("content") or "")
        choices = res.get("choices") or []
        if choices:
            msg = (choices[0] or {}).get("message") or {}
            return str(msg.get("content") or "")
        return ""
    content = getattr(res, "content", None)
    if content is not None:
        return str(content)
    choices = getattr(res, "choices", None)
    if choices:
        msg = getattr(choices[0], "message", None)
        if msg is not None:
            return str(getattr(msg, "content", "") or "")
    return ""


def _extract_json(text: str) -> Optional[dict]:
    try:
        from .agent import extract_json_object
        return extract_json_object(text)
    except Exception:
        m = re.search(r"\{.*\}", str(text or ""), re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
        return None


_SPEC_GUIDES = {
    "docx": '输出 JSON：{"title":"文档标题","blocks":[{"type":"heading","level":2,"text":"小标题"},'
            '{"type":"para","text":"段落"},{"type":"bullets","items":["要点1","要点2"]},'
            '{"type":"table","headers":["列1","列2"],"rows":[["a","b"]]}]}。blocks 里 type 仅用 '
            'title/heading/para/bullets/numbered/quote/code/table。',
    "pdf": '输出 JSON：{"title":"文档标题","blocks":[{"type":"heading","level":2,"text":"小标题"},'
           '{"type":"para","text":"段落"},{"type":"bullets","items":["要点1","要点2"]},'
           '{"type":"table","headers":["列1","列2"],"rows":[["a","b"]]}]}。blocks 里 type 仅用 '
           'title/heading/para/bullets/numbered/quote/code/table。',
    "md": '输出 JSON：{"title":"文档标题","blocks":[{"type":"heading","level":2,"text":"小标题"},{"type":"para","text":"段落"},'
          '{"type":"bullets","items":["要点1"]}]}。',
    "html": '输出 JSON：{"title":"页面标题","blocks":[{"type":"heading","level":2,"text":"小标题"},{"type":"para","text":"段落"},'
            '{"type":"bullets","items":["要点1"]}]}。',
    "xlsx": '输出 JSON：{"title":"表名","sheets":[{"name":"工作表1","columns":["列名1","列名2"],'
            '"rows":[["文本",123],["文本",456]]}]}。数字列用数值（不要加单位），可给 1-4 个工作表（如数据表/汇总表/图表数据），'
            '汇总行可用公式字符串如 "=SUM(B2:B10)"。',
    "pptx": '输出 JSON：{"title":"演示标题","slides":[{"title":"每页标题","bullets":["要点1","要点2","要点3"]}]}。'
            '每页 3-6 条要点，8-12 页，第一页为封面（可只给标题和副标题要点）。',
    "svg": '输出 JSON：{"type":"bar|line|pie|hbar","title":"图表标题","labels":["一","二","三"],'
           '"series":[{"name":"系列名","values":[10,20,30]}],"unit":"元"}。数值必须是数字。',
}


def generate_spec(prompt: str, kind: str, router, *, config: Optional[dict] = None) -> dict:
    """让大模型把一句话需求变成结构化生成描述（JSON）。"""
    kind = normalize_kind(kind)
    sys_msg = ("你是 AmikaNG 的内容生成规划器。根据用户需求输出一个严格合法的 JSON 对象（不要 markdown 代码块、不要多余解释），"
               "内容详实、专业、可直接交付，默认使用用户的语言（中文需求用中文）。" + _SPEC_GUIDES.get(kind, _SPEC_GUIDES["docx"]))
    res = router.chat([{"role": "system", "content": sys_msg}, {"role": "user", "content": str(prompt)}],
                      max_tokens=2000, temperature=0.4)
    raw = _chat_text(res)
    spec = _extract_json(raw)
    if isinstance(spec, dict) and spec:
        return spec
    # 退化：把模型自由文本当作 Markdown 正文
    if kind in ("docx", "pdf", "md", "html"):
        blocks = parse_markdown(raw)
        if not blocks and raw.strip():
            blocks = [{"type": "para", "text": raw.strip()}]
        return {"title": str(prompt).strip()[:60], "blocks": blocks}
    if kind == "pptx":
        slides = _slides_from_text(raw, str(prompt).strip()[:60])
        if slides:
            return {"title": str(prompt).strip()[:60], "slides": slides}
    raise MakerError("模型没有返回可解析的 JSON 结构，请换个说法或直接给出 --spec 文件 / Markdown 内容")


def _slides_from_text(text: str, default_title: str) -> list[dict]:
    """把 Markdown/纯文本拆成幻灯片（## 标题 → 一页；- 列表 → 要点）。"""
    slides, cur = [], None
    for line in str(text or "").split("\n"):
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^#{1,3}\s+(.*)$", s)
        if m:
            if cur and (cur["title"] or cur["bullets"]):
                slides.append(cur)
            cur = {"title": m.group(1).strip(), "bullets": []}
            continue
        if s.startswith(("- ", "* ", "• ")):
            if cur is None:
                cur = {"title": default_title, "bullets": []}
            cur["bullets"].append(re.sub(r"^[-*•]\s+", "", s))
        else:
            if cur is None:
                cur = {"title": default_title, "bullets": []}
            cur["bullets"].append(s)
    if cur and (cur["title"] or cur["bullets"]):
        slides.append(cur)
    return slides[:30]


# =========================================================================== 统一入口
def _resolve_out(kind: str, out, config, title: str) -> Path:
    if out:
        p = Path(str(out)).expanduser()
        if not p.suffix:
            p = p.with_suffix(EXTENSIONS[kind])
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        return p
    slug = _slug(title or kind)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return output_dir(config) / f"{slug}-{stamp}{EXTENSIONS[kind]}"


def make_from_spec(kind: str, spec, *, out=None, config: Optional[dict] = None, title: str = "",
                   open_after: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> dict:
    """按结构化描述生成文件并落盘。返回 {ok, kind, path, bytes, title}。"""
    kind = normalize_kind(kind)
    cfg = maker_cfg(config)
    if cfg.get("enabled", True) is False:
        raise MakerError("maker.enabled=false，已禁用内容生成")
    if not isinstance(spec, dict):
        raise MakerError("spec 必须是 JSON 对象")
    t = title or str(spec.get("title") or "")
    path = _resolve_out(kind, out, config, t)
    max_blocks = int(cfg.get("max_blocks") or 600)
    if kind in ("docx", "pdf", "md", "html"):
        blocks = spec.get("blocks") if isinstance(spec, dict) and "blocks" in spec else None
        if blocks is None and isinstance(spec, dict) and spec.get("text"):
            blocks = str(spec.get("text"))
        if blocks is None:
            blocks = [{"type": "para", "text": json.dumps(spec, ensure_ascii=False)[:2000]}]
        blocks = normalize_blocks(blocks)[:max_blocks]
        if kind == "docx":
            write_docx(path, blocks, title=t)
        elif kind == "pdf":
            write_pdf(path, blocks, title=t, config=config, log=log)
        elif kind == "md":
            write_markdown(path, blocks, title=t)
        else:
            write_html(path, blocks, title=t)
    elif kind == "xlsx":
        write_xlsx(path, spec.get("sheets") or ([spec] if spec.get("rows") else []), title=t)
    elif kind == "pptx":
        write_pptx(path, spec, title=t)
    elif kind == "svg":
        write_chart_svg(path, spec)
    opened = None
    want_open = cfg.get("open_after", False) if open_after is None else bool(open_after)
    if want_open:
        try:
            from . import localapps
            opened = localapps.open_target(str(path), config=config)
        except Exception as exc:
            opened = {"ok": False, "error": str(exc)}
    return {"ok": True, "kind": kind, "path": str(path), "bytes": path.stat().st_size if path.exists() else 0,
            "title": t, "opened": opened}


def make(kind: str, content, *, out=None, config: Optional[dict] = None, router=None, title: str = "",
         open_after: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> dict:
    """统一生成入口。

    content 可以是：dict（结构化 spec）/ JSON 字符串 / Markdown 文本 / 一句话需求（提供 router 时由大模型规划）。
    """
    kind = normalize_kind(kind)
    if isinstance(content, dict):
        return make_from_spec(kind, content, out=out, config=config, title=title, open_after=open_after, log=log)
    text = str(content or "").strip()
    if not text:
        raise MakerError("生成内容为空：请描述你要生成什么，或提供 --spec 文件")
    if text.startswith("{") and text.endswith("}"):
        try:
            spec = json.loads(text)
            if isinstance(spec, dict):
                return make_from_spec(kind, spec, out=out, config=config, title=title, open_after=open_after, log=log)
        except Exception:
            pass
    if router is not None:
        spec = generate_spec(text, kind, router, config=config)
        return make_from_spec(kind, spec, out=out, config=config, title=title, open_after=open_after, log=log)
    if kind == "svg":
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text)]
        if not nums:
            raise MakerError("生成图表需要数据（如：柱状图 120 90 150）或用 --spec 指定 JSON，或配置 AI 后由大模型规划")
        labels = [f"{i + 1}" for i in range(len(nums))]
        chart_type = "pie" if ("饼" in text or "pie" in text.lower()) else ("line" if ("折线" in text or "趋势" in text or "line" in text.lower()) else "bar")
        spec = {"type": chart_type, "title": title or "数据图表", "labels": labels,
                "series": [{"name": "数值", "values": nums}]}
        return make_from_spec(kind, spec, out=out, config=config, title=title, open_after=open_after, log=log)
    if kind == "xlsx":
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) <= 1:
            lines = [x.strip() for x in re.split(r"[;；]", text) if x.strip()]
        rows = []
        for ln in lines:
            if re.search(r"[,，\t|]", ln):
                rows.append([c.strip() for c in re.split(r"[,，\t|]", ln)])
            elif re.search(r"\s+", ln) and len(ln.split()) <= 4:
                rows.append(ln.split())
            else:
                rows.append([ln])
        if not rows:
            raise MakerError("生成表格需要表格内容（行/列文本、逗号/制表符分隔）或用 --spec 指定 JSON")
        spec = {"title": title or "表格", "sheets": [{"name": "Sheet1", "rows": rows}]}
        return make_from_spec(kind, spec, out=out, config=config, title=title, open_after=open_after, log=log)
    if kind == "pptx":
        slides = _slides_from_text(text, title or "演示文稿")
        return make_from_spec(kind, {"title": title or "演示文稿", "slides": slides}, out=out, config=config,
                              title=title, open_after=open_after, log=log)
    blocks = parse_markdown(text)
    return make_from_spec(kind, {"title": title, "blocks": blocks}, out=out, config=config, title=title,
                          open_after=open_after, log=log)


def make_from_prompt(kind: str, prompt: str, router, *, out=None, config: Optional[dict] = None, title: str = "",
                     open_after: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> dict:
    """一句话需求 → 大模型规划 → 生成本地文件。"""
    kind = normalize_kind(kind)
    spec = generate_spec(prompt, kind, router, config=config)
    return make_from_spec(kind, spec, out=out, config=config, title=title or str(spec.get("title") or prompt[:40]),
                          open_after=open_after, log=log)


def format_reply(result: dict) -> str:
    """生成结果的简短文本回执。"""
    icon = {"docx": "📄", "xlsx": "📊", "pptx": "🖥", "pdf": "📕", "md": "📝", "html": "🌐", "svg": "📈"}.get(result.get("kind"), "📄")
    return f"{icon} 已生成 {result.get('kind', '').upper()}：{result.get('path')}（{result.get('bytes', 0)} 字节）"
