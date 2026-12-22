"""长文处理模块（0.7.1）：文档导入 → 本地分块 → BM25 检索 → 带引用问答/分段摘要/长文写作。

设计目标：
- **任意长度**：书籍/论文/网页按固定窗口 + 重叠切块并持久化到 `data/longdoc/<doc_id>/`，不把全文塞进模型上下文。
- **可追溯**：每条检索/回答结果都带文档名、块序号、页码/小节与原文片段，方便核对引用。
- **零强依赖**：TXT/MD/HTML/EPUB/DOCX 用标准库解析；PDF 优先用随程序收编的 `pypdf`，缺失时回退内置简单提取器。
- **可离线**：没有可用 LLM 时仍可检索、抽取式问答、抽取式摘要；有 LLM（router.chat）时自动启用分段摘要与分段写作。
- **超长上下文切换**：估算输入 token，超过阈值时自动切换 `longdoc.long_context_model`（若已配置）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import time
import zipfile
import zlib
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable, Optional
from xml.etree import ElementTree as ET

from .config import config_base_dir

DEFAULT_LONGDOC_CONFIG = {
    "enabled": True,
    "store_dir": "data/longdoc",
    "chunk_size": 900,
    "chunk_overlap": 150,
    "top_k": 5,
    "max_context_chars": 6000,
    "context_switch_tokens": 6000,
    "long_context_model": "",
    "max_summary_chars": 3000,
    "retrieval_mode": "hybrid",     # hybrid（BM25 + 向量）/ bm25 / vector
    "vector_weight": 0.35,          # 混合检索中向量分数权重（0~1）
    "embedding_dim": 384,           # 本地哈希向量维度
}

_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_TOKEN_RE = re.compile(rf"[A-Za-z0-9_]+|[{_CJK}]+")
_SENT_RE = re.compile(r"(?<=[。！？!?；;])\s*|\n+|(?<=\.)\s+")
_HEADING_RE = re.compile(r"^(#{1,6}\s+.+|第[一二三四五六七八九十百千0-9]+[章节篇部回].*|Chapter\s+\d+.*)$", re.M)


class LongDocError(Exception):
    pass


# --------------------------------------------------------------------------- 文本工具
def normalize_text(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def estimate_tokens(text: str) -> int:
    """粗略估算 token：CJK 约 1 字/token，其他字符约 4 字符/token。"""
    s = str(text or "")
    cjk = len(re.findall(rf"[{_CJK}]", s))
    other = len(s) - cjk
    return int(cjk + other / 4.0 + 0.999)


def tokenize(text: str) -> list[str]:
    """中英混合分词：英文数字按词；中文按二元组（单字成词时保留单字）。"""
    out: list[str] = []
    lower = str(text or "").lower()
    for m in _TOKEN_RE.finditer(lower):
        tok = m.group(0)
        if re.match(r"^[a-z0-9_]+$", tok):
            out.append(tok)
        elif len(tok) == 1:
            out.append(tok)
        else:
            out.extend(tok[i:i + 2] for i in range(len(tok) - 1))
    return out


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_RE.split(str(text or "")) if p and p.strip()]
    return parts


def _doc_id_for(source: str) -> str:
    return "doc_" + hashlib.sha1(source.encode("utf-8", "ignore")).hexdigest()[:12]


# --------------------------------------------------------------------------- 文档加载
class _HTMLTextExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self._SKIP:
            self._skip += 1
        elif t in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"):
            self.parts.append("\n" + (("#" * int(t[1]) + " ") if t.startswith("h") and t[1:].isdigit() else ""))

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in self._SKIP and self._skip:
            self._skip -= 1
        elif t in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16", "big5", "latin-1"):
        try:
            txt = data.decode(enc)
            break
        except Exception:
            continue
    else:
        txt = data.decode("utf-8", "ignore")
    return txt


def _read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.startswith("word/") and n.endswith(".xml")]
        main = "word/document.xml" if "word/document.xml" in names else (names[0] if names else "")
        if not main:
            raise LongDocError("DOCX 内未找到 document.xml")
        xml = zf.read(main)
    root = ET.fromstring(xml)
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paras: list[str] = []
    for p in root.iter(w + "p"):
        buf: list[str] = []
        for node in p.iter():
            if node.tag == w + "t" and node.text:
                buf.append(node.text)
            elif node.tag == w + "tab":
                buf.append("\t")
            elif node.tag in (w + "br", w + "cr"):
                buf.append("\n")
        line = "".join(buf).strip()
        if line:
            paras.append(line)
    return "\n\n".join(paras)


def _read_pdf_fallback(data: bytes) -> str:
    """无 pypdf 时的极简 PDF 文本抽取（未压缩流 + FlateDecode，Tj/TJ）。"""
    texts: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = m.group(1)
        try:
            if b"/FlateDecode" in data[max(0, m.start() - 200):m.start()]:
                raw = zlib.decompress(raw)
        except Exception:
            continue
        if b"BT" not in raw:
            continue
        for bt in re.findall(rb"BT(.*?)ET", raw, re.S):
            chunks: list[str] = []
            for sm in re.finditer(rb"\((?:\\.|[^\\()])*\)|\[(?:.|\n)*?\]\s*TJ", bt):
                seg = sm.group(0)
                if seg.endswith(b"TJ"):
                    for lit in re.findall(rb"\((?:\\.|[^\\()])*\)", seg):
                        chunks.append(_pdf_literal(lit[1:-1]))
                else:
                    chunks.append(_pdf_literal(seg[1:-1]))
            if chunks:
                texts.append("".join(chunks))
    return "\n".join(texts)


def _pdf_literal(raw: bytes) -> str:
    raw = raw.replace(rb"\n", b"\n").replace(rb"\r", b"\r").replace(rb"\t", b"\t")
    raw = raw.replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "ignore")
    try:
        return raw.decode("utf-8")
    except Exception:
        return raw.decode("latin-1", "ignore")


def _read_pdf(path: Path) -> str:
    data = path.read_bytes()
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        pages: list[str] = []
        for page in reader.pages:
            try:
                t = page.extract_text() or ""
            except Exception:
                t = ""
            pages.append(normalize_text(t))
        text = "\n\f\n".join(pages)
        if text.strip():
            return text
    except Exception:
        pass
    return normalize_text(_read_pdf_fallback(data))


def _read_epub(path: Path) -> str:
    parts: list[str] = []
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith((".xhtml", ".html", ".htm", ".xml"))]
        names.sort()
        for n in names:
            try:
                parser = _HTMLTextExtractor()
                parser.feed(_decode_bytes(zf.read(n)))
                seg = normalize_text("".join(parser.parts))
                if seg:
                    parts.append(seg)
            except Exception:
                continue
    return "\n\f\n".join(parts)


def load_document(path: str | os.PathLike) -> dict:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise LongDocError(f"文件不存在: {p}")
    suffix = p.suffix.lower()
    if suffix in (".txt", ".md", ".markdown", ".csv", ".json", ".py", ".log", ".rst"):
        text = normalize_text(_decode_bytes(p.read_bytes()))
    elif suffix == ".docx":
        text = normalize_text(_read_docx(p))
    elif suffix == ".pdf":
        text = normalize_text(_read_pdf(p))
    elif suffix in (".html", ".htm", ".xhtml"):
        parser = _HTMLTextExtractor()
        parser.feed(_decode_bytes(p.read_bytes()))
        text = normalize_text("".join(parser.parts))
    elif suffix == ".epub":
        text = normalize_text(_read_epub(p))
    else:
        raise LongDocError(f"暂不支持的文件类型: {suffix}（支持 txt/md/html/pdf/docx/epub）")
    if not text:
        raise LongDocError(f"未提取到文本（可能是扫描件/纯图片 PDF）: {p.name}")
    return {"title": p.stem, "source": str(p), "format": suffix.lstrip("."), "text": text}


# --------------------------------------------------------------------------- 分块
@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    index: int
    text: str
    start: int
    end: int
    section: str = ""
    page: int = 1

    def to_dict(self) -> dict:
        return asdict(self)


def _section_positions(text: str) -> list[tuple[int, str]]:
    marks: list[tuple[int, str]] = []
    for m in _HEADING_RE.finditer(text):
        title = m.group(1).strip().lstrip("#").strip()
        if title:
            marks.append((m.start(), title[:80]))
    return marks


def split_text(text: str, doc_id: str = "doc", *, chunk_size: int = 900, overlap: int = 150) -> list[Chunk]:
    """按段落/句子边界切块，带重叠；保留页码（换页符 \\f）与最近标题。"""
    text = str(text or "")
    if not text.strip():
        return []
    chunk_size = max(120, int(chunk_size))
    overlap = max(0, min(int(overlap), chunk_size // 2))
    marks = _section_positions(text)
    page_breaks = [m.start() for m in re.finditer("\f", text)]

    def section_at(pos: int) -> str:
        title = ""
        for p, t in marks:
            if p <= pos:
                title = t
            else:
                break
        return title

    def page_at(pos: int) -> int:
        return 1 + sum(1 for b in page_breaks if b < pos)

    chunks: list[Chunk] = []
    n = len(text)
    start = 0
    idx = 0
    while start < n:
        while start < n and text[start].isspace():
            start += 1
        if start >= n:
            break
        hard_end = min(n, start + chunk_size)
        end = hard_end
        if end < n:
            # 优先在段落边界断开
            lo = start + int(chunk_size * 0.55)
            para = text.rfind("\n\n", lo, hard_end)
            if para > start:
                end = para
            else:
                best = -1
                for ch in "。！？!?；;\n. ":
                    pos = text.rfind(ch, lo, hard_end)
                    if pos > best:
                        best = pos
                if best > start:
                    end = best + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(Chunk(
                chunk_id=f"{doc_id}:{idx}", doc_id=doc_id, index=idx, text=piece,
                start=start, end=end, section=section_at(start), page=page_at(start),
            ))
            idx += 1
        if end >= n:
            break
        nxt = max(start + 1, end - overlap)
        # 下一块起点略向后对齐到空白，避免从词中间开始
        probe = nxt
        while probe < min(n, nxt + 30) and not text[probe].isspace():
            probe += 1
        start = probe if probe < end else nxt
    return chunks


# --------------------------------------------------------------------------- 持久化 + 检索
class LongDocStore:
    def __init__(self, root: str | os.PathLike, *, chunk_size: int = 900, chunk_overlap: int = 150,
                 retrieval_mode: str = "hybrid", vector_weight: float = 0.35, embedding_dim: int = 384):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.chunk_size = int(chunk_size)
        self.chunk_overlap = int(chunk_overlap)
        self.retrieval_mode = str(retrieval_mode or "hybrid").lower()
        if self.retrieval_mode not in ("hybrid", "bm25", "vector"):
            self.retrieval_mode = "hybrid"
        self.vector_weight = max(0.0, min(1.0, float(vector_weight)))
        self.embedding_dim = max(64, int(embedding_dim))
        self._cache: dict[str, tuple[float, dict, list[Chunk], list[list[str]]]] = {}
        self._vec_cache: dict[str, tuple[float, list[list[float]]]] = {}
        self._embedder = None

    def _embed(self, text: str) -> list[float]:
        if self._embedder is None:
            from .selfmodel.memory_store import HashingEmbedder
            self._embedder = HashingEmbedder(self.embedding_dim)
        return self._embedder.embed(text)

    def _vectors(self, doc_id: str, chunks: list[Chunk]) -> list[list[float]]:
        cp = self._doc_dir(doc_id) / "chunks.json"
        mtime = cp.stat().st_mtime if cp.is_file() else 0.0
        cached = self._vec_cache.get(doc_id)
        if cached and cached[0] == mtime:
            return cached[1]
        vecs = [self._embed(c.text[:4000]) for c in chunks]
        self._vec_cache[doc_id] = (mtime, vecs)
        return vecs

    # ---- 文档管理
    def _doc_dir(self, doc_id: str) -> Path:
        return self.root / doc_id

    def import_file(self, path: str | os.PathLike, *, title: Optional[str] = None,
                    chunk_size: Optional[int] = None, overlap: Optional[int] = None) -> dict:
        doc = load_document(path)
        src = str(Path(doc["source"]).resolve())
        doc_id = _doc_id_for(src)
        cs = int(chunk_size or self.chunk_size)
        ov = int(overlap if overlap is not None else self.chunk_overlap)
        text = doc["text"]
        chunks = split_text(text, doc_id, chunk_size=cs, overlap=ov)
        if not chunks:
            raise LongDocError(f"文档为空，无法分块: {path}")
        ddir = self._doc_dir(doc_id)
        if ddir.exists():
            shutil.rmtree(ddir)
        ddir.mkdir(parents=True, exist_ok=True)
        meta = {
            "doc_id": doc_id,
            "title": (title or doc["title"]).strip(),
            "source": src,
            "format": doc["format"],
            "chars": len(text),
            "pages": text.count("\f") + 1,
            "chunk_count": len(chunks),
            "chunk_size": cs,
            "chunk_overlap": ov,
            "imported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (ddir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        (ddir / "chunks.json").write_text(
            json.dumps([c.to_dict() for c in chunks], ensure_ascii=False), encoding="utf-8")
        self._cache.pop(doc_id, None)
        self._vec_cache.pop(doc_id, None)
        return meta

    def list_docs(self) -> list[dict]:
        out: list[dict] = []
        if not self.root.exists():
            return out
        for d in self.root.iterdir():
            mp = d / "meta.json"
            if d.is_dir() and mp.is_file():
                try:
                    out.append(json.loads(mp.read_text(encoding="utf-8")))
                except Exception:
                    continue
        out.sort(key=lambda m: str(m.get("imported_at") or ""), reverse=True)
        return out

    def get_doc(self, doc_id: str) -> dict:
        mp = self._doc_dir(doc_id) / "meta.json"
        if not mp.is_file():
            raise LongDocError(f"未找到文档: {doc_id}（用 list 查看已导入文档）")
        return json.loads(mp.read_text(encoding="utf-8"))

    def remove_doc(self, doc_id: str) -> bool:
        ddir = self._doc_dir(doc_id)
        if not ddir.exists():
            return False
        shutil.rmtree(ddir)
        self._cache.pop(doc_id, None)
        self._vec_cache.pop(doc_id, None)
        return True

    def _load_doc(self, doc_id: str):
        ddir = self._doc_dir(doc_id)
        cp = ddir / "chunks.json"
        mp = ddir / "meta.json"
        if not cp.is_file() or not mp.is_file():
            raise LongDocError(f"未找到文档: {doc_id}")
        mtime = cp.stat().st_mtime
        cached = self._cache.get(doc_id)
        if cached and cached[0] == mtime:
            return cached[1], cached[2], cached[3]
        meta = json.loads(mp.read_text(encoding="utf-8"))
        raw_chunks = json.loads(cp.read_text(encoding="utf-8"))
        chunks = [Chunk(**c) for c in raw_chunks]
        toks = [tokenize(c.text) for c in chunks]
        self._cache[doc_id] = (mtime, meta, chunks, toks)
        return meta, chunks, toks

    def status(self) -> dict:
        docs = self.list_docs()
        return {
            "root": str(self.root),
            "doc_count": len(docs),
            "chunk_count": sum(int(d.get("chunk_count") or 0) for d in docs),
            "chars": sum(int(d.get("chars") or 0) for d in docs),
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "docs": docs,
        }

    # ---- 检索（BM25 词面 + 本地向量余弦，可混合 / 单模式）
    def search(self, query: str, *, doc_ids: Optional[list[str]] = None,
               top_k: int = 5, mode: Optional[str] = None) -> list[dict]:
        q = str(query or "").strip()
        q_toks = tokenize(q)
        if not q_toks:
            return []
        use_mode = str(mode or self.retrieval_mode or "hybrid").lower()
        if use_mode not in ("hybrid", "bm25", "vector"):
            use_mode = "hybrid"
        all_docs = self.list_docs()
        if doc_ids:
            want = set(doc_ids)
            docs = [d for d in all_docs if d.get("doc_id") in want]
        else:
            docs = all_docs
        if not docs:
            return []
        entries: list[tuple[dict, Chunk, list[str], list[float]]] = []
        for d in docs:
            try:
                meta, chunks, toks = self._load_doc(str(d["doc_id"]))
                vecs = self._vectors(str(d["doc_id"]), chunks) if use_mode in ("hybrid", "vector") else []
            except Exception:
                continue
            for j, (c, t) in enumerate(zip(chunks, toks)):
                entries.append((meta, c, t, vecs[j] if j < len(vecs) else []))
        if not entries:
            return []
        N = len(entries)
        avgdl = sum(len(t) for _, _, t, _ in entries) / max(1, N)
        q_unique = list(dict.fromkeys(q_toks))
        df: dict[str, int] = {}
        for _, _, t, _ in entries:
            for tok in set(t):
                df[tok] = df.get(tok, 0) + 1
        idf = {tok: math.log(1.0 + (N - df.get(tok, 0) + 0.5) / (df.get(tok, 0) + 0.5)) for tok in q_unique}
        q_lower = q.lower()
        qvec = self._embed(q) if use_mode in ("hybrid", "vector") else []
        k1, b = 1.5, 0.75
        scored: list[tuple[float, dict, Chunk, float, float]] = []
        for meta, c, toks, vec in entries:
            bm25 = 0.0
            vector = 0.0
            tf: dict[str, int] = {}
            for tok in toks:
                if tok in idf:
                    tf[tok] = tf.get(tok, 0) + 1
            if tf:
                dl = len(toks)
                for tok, f in tf.items():
                    denom = f + k1 * (1.0 - b + b * dl / max(1.0, avgdl))
                    bm25 += idf[tok] * f * (k1 + 1.0) / denom
                if len(q_lower) >= 2:
                    cnt = c.text.lower().count(q_lower)
                    bm25 += 2.5 * math.log1p(cnt)
                bm25 += 0.15 * len(tf)
            elif q_lower in c.text.lower():
                bm25 = 1.0
            if vec and qvec and len(vec) == len(qvec):
                vector = max(0.0, sum(x * y for x, y in zip(vec, qvec)))
            if use_mode == "bm25":
                total = bm25
            elif use_mode == "vector":
                total = vector
            else:
                total = (1.0 - self.vector_weight) * bm25 + self.vector_weight * vector * 10.0
            if total <= 0.02 and vector < 0.12:
                continue
            scored.append((total, meta, c, bm25, vector))
        scored.sort(key=lambda x: (-x[0], -x[4], x[2].doc_id, x[2].index))
        out: list[dict] = []
        for score, meta, c, bm25, vector in scored[:max(1, int(top_k))]:
            out.append({
                "score": round(float(score), 4),
                "bm25": round(float(bm25), 4),
                "vector": round(float(vector), 4),
                "retrieval_mode": use_mode,
                "doc_id": c.doc_id,
                "title": meta.get("title") or c.doc_id,
                "chunk_id": c.chunk_id,
                "chunk_index": c.index,
                "section": c.section,
                "page": c.page,
                "start": c.start,
                "end": c.end,
                "text": c.text,
                "source": meta.get("source", ""),
            })
        return out

    # ---- 块读取（摘要/分段生成用）
    def iter_chunks(self, doc_id: str) -> list[Chunk]:
        _, chunks, _ = self._load_doc(doc_id)
        return chunks


# --------------------------------------------------------------------------- LLM 适配
def _llm_text(llm, messages: list[dict], *, model: Optional[str] = None,
              max_tokens: Optional[int] = None) -> str:
    """兼容可调用 llm(messages, model=..., max_tokens=...) / 单参数 callable / router 对象。"""
    if llm is None:
        raise LongDocError("未配置 LLM")
    fn: Callable = getattr(llm, "chat", llm) if not callable(llm) else llm
    last_exc: Optional[Exception] = None
    for attempt in (
        lambda: fn(messages, model=model, max_tokens=max_tokens),
        lambda: fn(messages, model=model),
        lambda: fn(messages),
    ):
        try:
            res = attempt()
            if isinstance(res, str):
                return res.strip()
            content = getattr(res, "content", None)
            if content is not None:
                return str(content).strip()
            if isinstance(res, dict):
                return str(res.get("content") or res.get("text") or "").strip()
            return str(res).strip()
        except TypeError as exc:
            last_exc = exc
            continue
    raise LongDocError(f"LLM 调用失败: {last_exc}")


def make_router_llm(config: dict):
    """从配置构建 router.chat 作为 llm；配置无可用后端时返回 None。"""
    try:
        from .hardware import detect_hardware
        from .router import ProviderRouter
        hw = detect_hardware()
        router = ProviderRouter.from_config(config, hardware=hw)
    except Exception:
        return None

    def _llm(messages, model=None, max_tokens=None):
        return router.chat(messages, model=model, max_tokens=max_tokens)

    _llm._router = router  # type: ignore[attr-defined]
    return _llm


# --------------------------------------------------------------------------- 问答
def build_context(results: list[dict], *, max_chars: int = 6000) -> tuple[str, list[dict]]:
    parts: list[str] = []
    used: list[dict] = []
    total = 0
    for i, r in enumerate(results, 1):
        head = f"[{i}] 《{r['title']}》"
        if r.get("page"):
            head += f" 第{r['page']}页"
        if r.get("section"):
            head += f" · {r['section']}"
        head += f"（块 #{r.get('chunk_index', 0)}）\n"
        remain = max(0, max_chars - total - len(head))
        if remain < 80:
            break
        body = r["text"]
        if len(body) > remain:
            body = body[:remain].rstrip() + "…"
        block = head + body + "\n\n"
        parts.append(block)
        total += len(block)
        used.append({**r, "cite_index": i})
    return "".join(parts).strip(), used


def citations_of(used: list[dict]) -> list[dict]:
    return [{
        "index": u.get("cite_index", i + 1),
        "doc_id": u.get("doc_id", ""),
        "title": u.get("title", ""),
        "chunk_id": u.get("chunk_id", ""),
        "chunk_index": u.get("chunk_index", 0),
        "page": u.get("page", 1),
        "section": u.get("section", ""),
        "score": u.get("score", 0.0),
        "preview": (u.get("text") or "")[:160],
    } for i, u in enumerate(used)]


def _extractive_answer(question: str, used: list[dict]) -> str:
    q_toks = set(tokenize(question))
    picks: list[tuple[float, int, str]] = []
    for u in used:
        n = u.get("cite_index", 1)
        for sent in split_sentences(u["text"]):
            clean = sent.strip()
            if len(clean) < 10 or _HEADING_RE.fullmatch(clean):
                continue
            s_toks = set(tokenize(sent))
            overlap = len(q_toks & s_toks)
            score = overlap / (1.0 + math.sqrt(len(s_toks) + 1)) + (0.5 if any(t in sent.lower() for t in tokenize(question) if len(t) > 1) else 0)
            picks.append((score, n, sent))
    if not picks:
        return "根据已检索到的片段，暂未找到可直接回答该问题的句子。"
    picks.sort(key=lambda x: x[0], reverse=True)
    top = picks[:4]
    top.sort(key=lambda x: x[1])
    lines = []
    seen = set()
    for _, n, sent in top:
        key = sent[:60]
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"- {sent} [{n}]")
    return "根据文档片段（抽取式回答，未使用大模型改写）：\n" + "\n".join(lines)


def answer(question: str, store: LongDocStore, *, llm=None, doc_ids: Optional[list[str]] = None,
           top_k: int = 5, max_context_chars: int = 6000, model: Optional[str] = None,
           max_tokens: Optional[int] = 1024, mode: Optional[str] = None) -> dict:
    question = str(question or "").strip()
    if not question:
        raise LongDocError("问题不能为空")
    results = store.search(question, doc_ids=doc_ids, top_k=top_k, mode=mode)
    if not results:
        return {"question": question, "answer": "在已导入的文档中没有检索到相关内容。", "citations": [],
                "mode": "empty", "used_chunks": 0, "tokens_estimated": estimate_tokens(question)}
    context, used = build_context(results, max_chars=max_context_chars)
    messages = [
        {"role": "system", "content": (
            "你是严谨的长文阅读助手。只能依据给出的文档片段回答，不得编造。"
            "每条结论后用 [编号] 标注来源；片段不足时明确说明缺少哪些信息。用与用户问题相同的语言回答。")},
        {"role": "user", "content": f"【文档片段】\n{context}\n\n【问题】\n{question}"},
    ]
    mode = "extractive"
    warning = ""
    text = ""
    if llm is not None:
        try:
            text = _llm_text(llm, messages, model=model, max_tokens=max_tokens)
            mode = "llm"
        except Exception as exc:
            warning = f"LLM 调用失败，已回退抽取式回答: {type(exc).__name__}: {exc}"
    if not text:
        text = _extractive_answer(question, used)
    return {
        "question": question,
        "answer": text,
        "citations": citations_of(used),
        "mode": mode,
        "warning": warning,
        "used_chunks": len(used),
        "context_chars": len(context),
        "tokens_estimated": estimate_tokens(context) + estimate_tokens(question),
    }


# --------------------------------------------------------------------------- 摘要（map-reduce）
def _extractive_summary(chunks: Iterable[Chunk], max_chars: int = 1200) -> str:
    pieces: list[str] = []
    budget = max(200, int(max_chars))
    used = 0
    for c in chunks:
        for sent in split_sentences(c.text):
            if len(sent) < 12:
                continue
            if used + len(sent) + 2 > budget:
                break
            pieces.append(f"{sent} [{c.index}]")
            used += len(sent) + 4
        if used >= budget:
            break
    return "\n".join(pieces)


def _group_chunks(chunks: list[Chunk], max_chars: int) -> list[list[Chunk]]:
    groups: list[list[Chunk]] = []
    cur: list[Chunk] = []
    size = 0
    for c in chunks:
        if cur and size + len(c.text) > max_chars:
            groups.append(cur)
            cur, size = [], 0
        cur.append(c)
        size += len(c.text)
    if cur:
        groups.append(cur)
    return groups


def summarize(doc_id: str, store: LongDocStore, *, llm=None, model: Optional[str] = None,
              max_chars: int = 3000, group_chars: int = 6000,
              max_tokens: Optional[int] = 700) -> dict:
    meta = store.get_doc(doc_id)
    chunks = store.iter_chunks(doc_id)
    groups = _group_chunks(chunks, max(800, int(group_chars)))
    mode = "llm" if llm is not None else "extractive"
    warning = ""
    map_summaries: list[str] = []
    if llm is not None:
        try:
            for gi, group in enumerate(groups, 1):
                body = "\n\n".join(f"[块{c.index}] {c.text}" for c in group)
                msgs = [
                    {"role": "system", "content": "你是摘要助手。提炼要点、关键数据与结论，保留专有名词；不要编造，用简洁中文分条输出。"},
                    {"role": "user", "content": f"这是《{meta.get('title')}》第 {gi}/{len(groups)} 部分的原文，请总结：\n\n{body}"},
                ]
                map_summaries.append(_llm_text(llm, msgs, model=model, max_tokens=max_tokens))
            # reduce：逐层合并直到单个摘要
            level = map_summaries
            round_no = 0
            while len(level) > 1 and round_no < 6:
                nxt: list[str] = []
                for i in range(0, len(level), 4):
                    batch = level[i:i + 4]
                    if len(batch) == 1:
                        nxt.append(batch[0])
                        continue
                    joined = "\n\n".join(f"【分段摘要{i + j + 1}】\n{t}" for j, t in enumerate(batch))
                    msgs = [
                        {"role": "system", "content": "把若干分段摘要合并成一份连贯总结，去重、保留关键结论与数字。"},
                        {"role": "user", "content": f"《{meta.get('title')}》分段摘要合并：\n\n{joined}"},
                    ]
                    nxt.append(_llm_text(llm, msgs, model=model, max_tokens=max_tokens))
                level = nxt
                round_no += 1
            final = "\n".join(level)
        except Exception as exc:
            warning = f"LLM 摘要失败，已回退抽取式摘要: {type(exc).__name__}: {exc}"
            mode = "extractive"
            final = _extractive_summary(chunks, max_chars)
            map_summaries = []
    else:
        final = _extractive_summary(chunks, max_chars)
    return {
        "doc_id": doc_id,
        "title": meta.get("title"),
        "summary": final,
        "mode": mode,
        "warning": warning,
        "chunks": len(chunks),
        "map_groups": len(groups),
        "map_summaries": map_summaries if mode == "llm" else [],
    }


# --------------------------------------------------------------------------- 长文写作（大纲 + 分段生成）
def _default_outline(topic: str, sections: int) -> list[dict]:
    base = [
        ("引言与背景", ["问题背景", "核心概念与范围"]),
        ("现状与关键问题", ["现状梳理", "主要矛盾与缺口"]),
        ("核心分析", ["分论点一", "证据与论证"]),
        ("案例或应用", ["具体案例", "落地路径与注意事项"]),
        ("结论与建议", ["主要结论", "后续行动建议"]),
        ("附录与参考资料", ["术语表", "参考资料"]),
    ]
    out = [{"title": t, "points": p} for t, p in base[:max(1, sections)]]
    out[0]["points"] = [f"围绕「{topic}」说明背景", "界定讨论范围"]
    return out


def _parse_outline(text: str, topic: str, sections: int) -> list[dict]:
    try:
        from .agent import extract_json_object
        obj = extract_json_object(text)
    except Exception:
        obj = None
    if isinstance(obj, dict) and isinstance(obj.get("sections"), list) and obj["sections"]:
        out = []
        for s in obj["sections"]:
            if isinstance(s, dict):
                out.append({"title": str(s.get("title") or "小节").strip(),
                            "points": [str(p) for p in (s.get("points") or []) if str(p).strip()]})
            elif str(s).strip():
                out.append({"title": str(s).strip(), "points": []})
        if out:
            return out[:max(1, int(sections))]
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.、)])\s*", "", ln).strip() for ln in str(text or "").splitlines()]
    lines = [ln for ln in lines if 2 <= len(ln) <= 60]
    if len(lines) >= 2:
        return [{"title": ln, "points": []} for ln in lines[:max(1, int(sections))]]
    return _default_outline(topic, sections)


def write_document(topic: str, *, llm=None, store: Optional[LongDocStore] = None,
                   doc_ids: Optional[list[str]] = None, model: Optional[str] = None,
                   sections: int = 5, target_chars: int = 3000, outline: Optional[list] = None,
                   top_k: int = 3, max_tokens: Optional[int] = 900) -> dict:
    """长文写作：先生成大纲，再逐节生成（可结合本地文档检索引用），最后拼成 Markdown。"""
    topic = str(topic or "").strip()
    if not topic:
        raise LongDocError("写作主题不能为空")
    sections = max(1, min(20, int(sections)))
    warning = ""
    mode = "llm" if llm is not None else "fallback"
    # 1) 大纲
    ol: Optional[list[dict]] = None
    if outline:
        ol = []
        for s in outline:
            if isinstance(s, dict):
                ol.append({"title": str(s.get("title") or "小节"), "points": [str(p) for p in (s.get("points") or [])]})
            else:
                ol.append({"title": str(s), "points": []})
        ol = ol[:sections]
    elif llm is not None:
        try:
            msgs = [
                {"role": "system", "content": "你是长文写作策划。只输出 JSON，不要解释。格式：{\"title\":\"标题\",\"sections\":[{\"title\":\"小节标题\",\"points\":[\"要点1\",\"要点2\"]}]}。"},
                {"role": "user", "content": f"为主题「{topic}」设计 {sections} 个小节的大纲，逻辑递进、标题具体。"},
            ]
            ol = _parse_outline(_llm_text(llm, msgs, model=model, max_tokens=700), topic, sections)
        except Exception as exc:
            warning = f"大纲生成失败，已用默认大纲: {type(exc).__name__}: {exc}"
    if not ol:
        ol = _default_outline(topic, sections)
    if len(ol) < sections:
        extra = _default_outline(topic, sections)[len(ol):]
        ol.extend(extra[:sections - len(ol)])
    # 2) 逐节生成
    per_section = max(180, int(target_chars) // max(1, len(ol)))
    result_sections: list[dict] = []
    for si, sec in enumerate(ol, 1):
        sec_title = str(sec.get("title") or f"第{si}节")
        points = sec.get("points") or []
        context = ""
        cites: list[dict] = []
        if store is not None:
            hits = store.search(f"{topic} {sec_title} " + " ".join(points), doc_ids=doc_ids, top_k=top_k)
            if hits:
                context, used = build_context(hits, max_chars=3500)
                cites = citations_of(used)
        content = ""
        if llm is not None:
            try:
                outline_txt = "\n".join(f"{i + 1}. {s.get('title')}" + (f"：{'；'.join(s.get('points') or [])}" if s.get("points") else "")
                                        for i, s in enumerate(ol))
                sys = ("你是专业长文写作者。按给定大纲逐节写作；语言准确连贯，不空泛套话；"
                       "若给出参考资料，仅可基于资料中的事实引用并在句末用 [编号] 标注，不得编造来源。")
                user = (f"主题：{topic}\n完整大纲：\n{outline_txt}\n\n"
                        f"现在只写第 {si}/{len(ol)} 节「{sec_title}」，要点：{'；'.join(points) or '自行展开'}。\n"
                        f"目标长度约 {per_section} 字，使用 Markdown 正文（不要重复写节标题）。")
                if context:
                    user += f"\n\n【可参考资料】\n{context}"
                content = _llm_text(llm, [{"role": "system", "content": sys}, {"role": "user", "content": user}],
                                    model=model, max_tokens=max_tokens)
            except Exception as exc:
                warning = (warning + "；" if warning else "") + f"第{si}节生成失败已回退模板: {type(exc).__name__}: {exc}"
        if not content:
            mode = "fallback"
            paras = [f"本节围绕「{topic}」的「{sec_title}」展开。"]
            for p in points or ["核心观点", "依据与说明"]:
                paras.append(f"- {p}：需要结合具体事实、数据或案例进一步展开论证。")
            if cites:
                paras.append("可参考已导入文档中的相关片段：" + "；".join(f"[{c['index']}]" for c in cites) + "。")
            elif context:
                paras.append(context[:600])
            content = "\n\n".join(paras)
        result_sections.append({"index": si, "title": sec_title, "points": points,
                                "content": content.strip(), "citations": cites})
    title = topic if len(topic) <= 40 else topic[:40]
    md = f"# {title}\n\n" + "\n\n".join(f"## {s['index']}. {s['title']}\n\n{s['content']}" for s in result_sections) + "\n"
    return {
        "topic": topic, "title": title, "outline": ol, "sections": result_sections,
        "markdown": md, "mode": mode, "warning": warning, "target_chars": target_chars,
    }


# --------------------------------------------------------------------------- 超长上下文切换策略
def choose_model_for_messages(messages: list[dict], config: dict, *, current_model: Optional[str] = None) -> dict:
    cfg = dict(DEFAULT_LONGDOC_CONFIG)
    cfg.update((config or {}).get("longdoc") or {})
    tokens = sum(estimate_tokens(str(m.get("content") or "")) for m in (messages or []))
    threshold = int(cfg.get("context_switch_tokens") or 6000)
    long_model = str(cfg.get("long_context_model") or "").strip()
    switched = bool(long_model and tokens > threshold)
    return {
        "model": long_model if switched else current_model,
        "switched": switched,
        "tokens": tokens,
        "threshold": threshold,
        "long_context_model": long_model,
    }


def chat_with_long_context(router, messages: list[dict], config: dict, *, model: Optional[str] = None,
                           max_tokens: Optional[int] = None, temperature: Optional[float] = None):
    plan = choose_model_for_messages(messages, config, current_model=model)
    chosen = plan["model"]
    try:
        res = router.chat(messages, model=chosen, max_tokens=max_tokens, temperature=temperature)
    except Exception:
        if plan["switched"] and model and model != chosen:
            res = router.chat(messages, model=model, max_tokens=max_tokens, temperature=temperature)
        else:
            raise
    return res, plan


def store_from_config(config: dict, config_path: Optional[str | os.PathLike] = None) -> LongDocStore:
    cfg = dict(DEFAULT_LONGDOC_CONFIG)
    cfg.update((config or {}).get("longdoc") or {})
    raw = str(cfg.get("store_dir") or "data/longdoc")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        base = config_base_dir(config) if config.get("_config_path") else (
            Path(config_path).resolve().parent if config_path else Path(__file__).resolve().parents[1])
        p = (base / p).resolve()
    try:
        from . import storage
        p = storage.resolve_dir(config, p, purpose="longdoc", create=True)
    except Exception:
        pass
    return LongDocStore(p, chunk_size=int(cfg.get("chunk_size") or 900),
                        chunk_overlap=int(cfg.get("chunk_overlap") or 150),
                        retrieval_mode=str(cfg.get("retrieval_mode") or "hybrid"),
                        vector_weight=float(cfg.get("vector_weight") if cfg.get("vector_weight") is not None else 0.35),
                        embedding_dim=int(cfg.get("embedding_dim") or 384))


def longdoc_cfg(config: dict) -> dict:
    cfg = dict(DEFAULT_LONGDOC_CONFIG)
    cfg.update((config or {}).get("longdoc") or {})
    return cfg