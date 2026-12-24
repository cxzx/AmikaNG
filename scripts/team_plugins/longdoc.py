"""本地长文处理（零成本，不调模型）。

问题：旧 long_digest() 只能 read_text 读 txt/md，且每段都要打一次 copilot
大模型——一份 6 万字文档=7 次付费调用，还经常失败。长文检索是刚需，
不能靠烧钱。

做法：分块 → 抽取式打分（词频×位置×数字/专名/标题加成）→ 出大纲+关键句。
真需要"读懂并重写"时再让模型看摘要，而不是把全文灌进去。
支持 .md/.txt/.py/.log/.json/.docx/.xlsx/.html。
"""

from __future__ import annotations

import re
from pathlib import Path

SENT = re.compile(r"[^。！？；\n\.\!\?;]+[。！？；\.\!\?;]?")
HEAD = re.compile(r"^(#{1,6})\s+(.*)$", re.M)
NUM = re.compile(r"\d+(?:\.\d+)?%?|[A-Za-z_][A-Za-z0-9_\.]{3,}")


def read_any(path: str | Path) -> str:
    """按后缀抽纯文本。读不了就抛 ValueError，让上层记 blocked 而不是瞎猜。"""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"文件不存在：{p}")
    suf = p.suffix.lower()
    if suf == ".docx":
        from docx import Document
        doc = Document(str(p))
        parts = [para.text for para in doc.paragraphs]
        for tb in doc.tables:
            for row in tb.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    if suf == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(str(p), read_only=True, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"## 工作表 {ws.title}")
            for row in ws.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    parts.append(" | ".join("" if v is None else str(v) for v in row))
        wb.close()
        return "\n".join(parts)
    if suf == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(p))
        parts = []
        for i, page in enumerate(reader.pages[:200], 1):
            try:
                parts.append(f"## 第 {i} 页\n{page.extract_text() or ''}")
            except Exception:  # noqa: BLE001
                parts.append(f"## 第 {i} 页\n（抽取失败）")
        return "\n".join(parts)
    if suf in (".html", ".htm"):
        from lxml import html as LH
        tree = LH.fromstring(p.read_text(encoding="utf-8", errors="ignore"))
        for bad in tree.xpath("//script|//style|//nav|//footer"):
            bad.getparent().remove(bad)
        return re.sub(r"\n{3,}", "\n\n", tree.text_content())
    return p.read_text(encoding="utf-8", errors="replace")


def _tokens(text: str) -> list[str]:
    cjk = re.findall(r"[\u4e00-\u9fff]{2}", text or "")
    words = [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{1,}", text or "")]
    return cjk + words


def outline(text: str, cap: int = 40) -> list[str]:
    return [f"{'  ' * (len(h[0]) - 1)}- {h[1].strip()}" for h in HEAD.findall(text)][:cap]


def key_sentences(text: str, k: int = 24) -> list[str]:
    """抽取式：tf × 位置权重 × 数字/专名权重，去重后按原文顺序返回。"""
    sents = [s.strip() for s in SENT.findall(text) if 12 <= len(s.strip()) <= 400]
    if not sents:
        return []
    df: dict[str, int] = {}
    toks = [_tokens(s) for s in sents]
    for ts in toks:
        for t in set(ts):
            df[t] = df.get(t, 0) + 1
    n = len(sents)
    scored = []
    for i, (s, ts) in enumerate(zip(sents, toks)):
        if not ts:
            continue
        base = sum(1.0 / (1 + df[t]) for t in ts) / len(ts)
        pos = 1.25 if i < n * 0.15 else 1.0          # 开头信息密度高
        bonus = 1.0 + 0.15 * min(3, len(NUM.findall(s)))  # 带数字/文件名/接口名的句子更值钱
        scored.append((base * pos * bonus, i, s))
    scored.sort(reverse=True)
    picked = sorted(scored[:k], key=lambda x: x[1])
    seen, out = set(), []
    for _, _, s in picked:
        key = s[:24]
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def digest(path: str | Path, max_chars: int = 6000, k: int = 24) -> str:
    """一份长文 → 结构化摘要。零模型调用，几十万字也是秒级。"""
    text = read_any(path)
    total = len(text)
    dels = text.split("\n")
    heads = outline(text)
    body = [d for d in dels if d.strip() and not d.lstrip().startswith("#")]
    joined = "\n".join(body)
    keys = key_sentences(joined, k=k)
    parts = [f"【本地摘要】{Path(path).name}｜全文 {total} 字｜{len(dels)} 行"]
    if heads:
        parts.append("\n## 大纲\n" + "\n".join(heads))
    if keys:
        parts.append("\n## 关键句（抽取式，按原文顺序）\n"
                     + "\n".join(f"- {s}" for s in keys))
    if total <= max_chars:
        parts.append("\n## 原文（未超限，直接给全）\n" + text)
    out = "\n".join(parts)
    return out[: max_chars + 4000]