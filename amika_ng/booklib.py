"""5000 本书级本地书库（0.13.0）：SQLite 磁盘索引，两阶段检索。

为什么不用 longdoc 的目录式存储直接装 5000 本？
  longdoc.LongDocStore 每次 search 都要把所有文档的 chunks 全量读进内存逐块算分，
  文档一多内存与耗时线性膨胀，5000 本时不可用。

本模块的两阶段设计：
  阶段 1（书级粗筛）：每本书入库时抽取高频词画像（默认 400 个词，剔除停用词），
      写入 SQLite 倒排表 book_terms(term, book_id, tf)；查询时只用倒排表打分，
      选出得分最高的 candidates（默认 8）本候选书。倒排规模 ≈ 书数 × 400，
      5000 本约 200 万行，SQLite 单文件即可承载。
  阶段 2（块级精排）：只把候选书的 chunks 读出来做 BM25 精排，返回与 longdoc.search
      相同字段的结果（含书名/章节/页码/块号/原文），可直接复用 longdoc.build_context、
      citations_of、_extractive_answer 生成带引用的回答。

支持 txt/md/html/pdf/docx/epub（复用 longdoc.load_document 与 split_text 分块）。
目录导入是增量的：按文件绝对路径 + 大小 + mtime 跳过未变化文件，可断点续建。
"""
from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable, Optional

from . import longdoc as ld

DEFAULT_BOOKS_CONFIG = {
    "enabled": True,
    "index_path": "data/books/index.sqlite3",
    "chunk_size": 900,
    "chunk_overlap": 150,
    "profile_terms": 400,     # 每本书保留的高频词画像词数（书级倒排规模上限）
    "candidates": 8,          # 粗筛候选书数量（进入块级精排）
    "top_k": 5,
    "max_context_chars": 6000,
    "capacity_target_books": 5000,
}

SUPPORTED_SUFFIXES = (".txt", ".md", ".markdown", ".html", ".htm", ".xhtml", ".pdf", ".docx", ".epub")

# 高频停用词（不进入书级画像，避免浪费画像名额）
_STOP_TERMS = {
    "的", "了", "是", "在", "和", "我", "也", "就", "都", "而", "及", "与", "着", "或", "把", "被", "让", "给",
    "这", "那", "他", "她", "它", "们", "你", "您", "之", "其", "为", "以", "于", "上", "下", "中", "里",
    "一个", "这个", "那个", "我们", "他们", "你们", "自己", "没有", "可以", "不是", "就是", "什么", "因为",
    "所以", "但是", "如果", "已经", "还是", "这样", "那样", "这些", "那些", "以及", "或者", "然后", "而且",
    "the", "and", "of", "to", "in", "a", "is", "that", "it", "for", "on", "with", "as", "was", "at", "by",
    "this", "be", "are", "from", "or", "an", "not", "but", "they", "you", "we", "he", "she", "his", "her",
}

_BOOK_ID_PREFIX = "bk_"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT
);
CREATE TABLE IF NOT EXISTS books (
    book_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source TEXT DEFAULT '',
    format TEXT DEFAULT '',
    chars INTEGER DEFAULT 0,
    chunks INTEGER DEFAULT 0,
    tokens INTEGER DEFAULT 0,
    added_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS files (
    source TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    size INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    added_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    section TEXT DEFAULT '',
    page INTEGER DEFAULT 1,
    text TEXT NOT NULL,
    dl INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id, idx);
CREATE TABLE IF NOT EXISTS terms (
    term TEXT PRIMARY KEY,
    df INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS book_terms (
    term TEXT NOT NULL,
    book_id TEXT NOT NULL,
    tf INTEGER NOT NULL,
    PRIMARY KEY (term, book_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_bt_book ON book_terms(book_id);
"""


class BookError(ValueError):
    """书库操作错误。"""


def _book_id_for(source: str) -> str:
    return _BOOK_ID_PREFIX + hashlib.sha1(source.encode("utf-8", "ignore")).hexdigest()[:12]


def _resolve_index_path(raw: str, config: Optional[dict] = None, config_path=None) -> Path:
    p = Path(str(raw or "data/books/index.sqlite3")).expanduser()
    if p.is_absolute():
        return p
    if config and config.get("_config_path"):
        base = Path(str(config["_config_path"])).resolve().parent
    elif config_path:
        base = Path(config_path).resolve().parent
    else:
        base = Path(__file__).resolve().parents[1]
    return (base / p).resolve()


def books_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_BOOKS_CONFIG)
    cfg.update((config or {}).get("books") or {})
    return cfg


def books_from_config(config: Optional[dict], config_path=None) -> "BookIndex":
    cfg = books_cfg(config)
    raw = cfg.get("index_path") or DEFAULT_BOOKS_CONFIG["index_path"]
    path = _resolve_index_path(raw, config, config_path)
    try:
        from . import storage
        path = storage.resolve_file(config, path, purpose="books")
    except Exception:
        pass
    return BookIndex(path, chunk_size=int(cfg.get("chunk_size") or 900),
                     chunk_overlap=int(cfg.get("chunk_overlap") if cfg.get("chunk_overlap") is not None else 150),
                     profile_terms=int(cfg.get("profile_terms") or 400),
                     candidates=int(cfg.get("candidates") or 8),
                     top_k=int(cfg.get("top_k") or 5),
                     max_context_chars=int(cfg.get("max_context_chars") or 6000))


class BookIndex:
    """SQLite 磁盘书库索引。每个方法独立开关连接，Windows 下无文件占用问题。"""

    def __init__(self, path, *, chunk_size: int = 900, chunk_overlap: int = 150,
                 profile_terms: int = 400, candidates: int = 8, top_k: int = 5,
                 max_context_chars: int = 6000):
        p = Path(path).expanduser()
        if p.suffix == "":
            p = p / "index.sqlite3"
        self.path = p.resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.chunk_size = max(120, int(chunk_size))
        self.chunk_overlap = max(0, int(chunk_overlap))
        self.profile_terms = max(20, int(profile_terms))
        self.candidates = max(1, int(candidates))
        self.top_k = max(1, int(top_k))
        self.max_context_chars = int(max_context_chars)
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA)
            conn.execute("INSERT OR IGNORE INTO meta(k, v) VALUES('schema_version', '1')")
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ 连接
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=60)
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-32000")
        return conn

    # ------------------------------------------------------------------ 写入
    def _delete_book_rows(self, conn: sqlite3.Connection, book_id: str) -> int:
        cur = conn.execute("DELETE FROM chunks WHERE book_id=?", (book_id,))
        removed = cur.rowcount or 0
        conn.execute("DELETE FROM book_terms WHERE book_id=?", (book_id,))
        conn.execute("DELETE FROM books WHERE book_id=?", (book_id,))
        conn.execute("DELETE FROM files WHERE book_id=?", (book_id,))
        return removed

    def add_text(self, text: str, title: str = "未命名", *, source: str = "", fmt: str = "txt",
                 chunk_size: Optional[int] = None, overlap: Optional[int] = None,
                 touch_file: bool = False) -> dict:
        """把一段完整文本分块入索引（同 source 重复导入会先删旧数据再写）。"""
        text = str(text or "")
        if not text.strip():
            raise BookError("文本为空，无法入库")
        cs = int(chunk_size or self.chunk_size)
        ov = int(overlap if overlap is not None else self.chunk_overlap)
        src = str(source or title)
        title = str(title or "").strip() or "未命名"
        book_id = _book_id_for(src)
        chunks = ld.split_text(text, book_id, chunk_size=cs, overlap=ov)
        if not chunks:
            raise BookError("文本分块为空")
        counts: Counter = Counter()
        rows = []
        total_tokens = 0
        for c in chunks:
            toks = ld.tokenize(c.text)
            dl = len(toks) or 1
            total_tokens += dl
            for t in toks:
                counts[t] += 1
            rows.append((book_id, int(c.index), str(getattr(c, "section", "") or ""),
                         int(getattr(c, "page", 1) or 1), c.text, dl))
        prof = [(t, n) for t, n in counts.items() if t not in _STOP_TERMS and len(t) >= 1]
        prof.sort(key=lambda x: (-x[1], x[0]))
        prof = prof[: self.profile_terms]
        now = time.time()
        conn = self._connect()
        try:
            self._delete_book_rows(conn, book_id)
            conn.execute(
                "INSERT INTO books(book_id, title, source, format, chars, chunks, tokens, added_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (book_id, title, src, fmt, len(text), len(chunks), total_tokens, now, now))
            conn.executemany(
                "INSERT INTO chunks(book_id, idx, section, page, text, dl) VALUES(?,?,?,?,?,?)", rows)
            conn.executemany(
                "INSERT INTO book_terms(term, book_id, tf) VALUES(?,?,?)", [(t, book_id, n) for t, n in prof])
            conn.executemany(
                "INSERT INTO terms(term, df) VALUES(?, 1) ON CONFLICT(term) DO UPDATE SET df = df + 1",
                [(t,) for t, _ in prof])
            if touch_file:
                try:
                    stt = os.stat(src)
                    conn.execute(
                        "INSERT INTO files(source, book_id, size, mtime, added_at) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(source) DO UPDATE SET book_id=excluded.book_id, size=excluded.size, "
                        "mtime=excluded.mtime, added_at=excluded.added_at",
                        (src, book_id, stt.st_size, stt.st_mtime, now))
                except OSError:
                    pass
            conn.commit()
        finally:
            conn.close()
        return {"book_id": book_id, "title": title, "source": src, "chars": len(text),
                "chunks": len(chunks), "tokens": total_tokens, "profile_terms": len(prof)}

    def add_file(self, path, title: Optional[str] = None, *, chunk_size: Optional[int] = None,
                 overlap: Optional[int] = None) -> dict:
        """导入单个 txt/md/html/pdf/docx/epub 文件。"""
        p = Path(path).expanduser().resolve()
        if not p.is_file():
            raise BookError(f"文件不存在: {p}")
        doc = ld.load_document(p)
        fmt = str(doc.get("format") or p.suffix.lstrip("."))
        rec = self.add_text(doc["text"], title=(title or doc.get("title") or p.stem), source=str(p),
                            fmt=fmt, chunk_size=chunk_size, overlap=overlap, touch_file=True)
        return rec

    def add_directory(self, root, *, recursive: bool = True, limit: Optional[int] = None,
                      chunk_size: Optional[int] = None, overlap: Optional[int] = None,
                      progress: Optional[Callable[[int, int, str], None]] = None) -> dict:
        """增量导入目录（按 路径+大小+mtime 跳过未变化文件）。"""
        rootp = Path(root).expanduser().resolve()
        if not rootp.exists():
            raise BookError(f"目录不存在: {rootp}")
        files = [rootp] if rootp.is_file() else []
        if rootp.is_dir():
            it = rootp.rglob("*") if recursive else rootp.glob("*")
            for f in sorted(it):
                if not f.is_file():
                    continue
                if f.suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                if "__pycache__" in f.parts or f.name.startswith("."):
                    continue
                files.append(f)
        if limit is not None:
            files = files[: max(0, int(limit))]
        summary = {"root": str(rootp), "found": len(files), "added": 0, "skipped": 0, "failed": 0,
                   "errors": [], "total_books": 0, "total_chunks": 0}
        conn = self._connect()
        try:
            states: dict[str, tuple] = {}
            for row in conn.execute("SELECT f.source, f.size, f.mtime, b.book_id FROM files f "
                                    "LEFT JOIN books b ON b.book_id = f.book_id"):
                states[str(row[0])] = (row[1], row[2], row[3])
        finally:
            conn.close()
        total = len(files)
        for i, f in enumerate(files, 1):
            try:
                st = f.stat()
                prev = states.get(str(f))
                if prev and prev[2] is not None and int(prev[0] or -1) == int(st.st_size) and \
                        abs(float(prev[1] or 0) - float(st.st_mtime)) < 1e-6:
                    summary["skipped"] += 1
                    if progress:
                        progress(i, total, f.name)
                    continue
                self.add_file(f, chunk_size=chunk_size, overlap=overlap)
                summary["added"] += 1
            except Exception as exc:
                summary["failed"] += 1
                if len(summary["errors"]) < 20:
                    summary["errors"].append({"path": str(f), "error": f"{type(exc).__name__}: {exc}"})
            if progress:
                progress(i, total, f.name)
        st = self.stats()
        summary["total_books"] = st["books"]
        summary["total_chunks"] = st["chunks"]
        return summary

    def remove_book(self, book_id: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute("SELECT 1 FROM books WHERE book_id=?", (book_id,)).fetchone()
            if not row:
                return False
            self._delete_book_rows(conn, book_id)
            conn.commit()
            return True
        finally:
            conn.close()

    # ------------------------------------------------------------------ 查询/统计
    def list_books(self, limit: int = 200, offset: int = 0) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT book_id, title, source, format, chars, chunks, tokens, updated_at FROM books "
                "ORDER BY updated_at DESC, title LIMIT ? OFFSET ?", (int(limit), int(offset))).fetchall()
        finally:
            conn.close()
        return [{"book_id": r[0], "title": r[1], "source": r[2], "format": r[3], "chars": r[4],
                 "chunks": r[5], "tokens": r[6], "updated_at": r[7]} for r in rows]

    def stats(self) -> dict:
        conn = self._connect()
        try:
            b = conn.execute("SELECT COUNT(*), COALESCE(SUM(chars),0), COALESCE(SUM(chunks),0), "
                             "COALESCE(SUM(tokens),0) FROM books").fetchone()
            n_terms = conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0]
            n_post = conn.execute("SELECT COUNT(*) FROM book_terms").fetchone()[0]
        finally:
            conn.close()
        books = int(b[0] or 0)
        size_mb = self.path.stat().st_size / 1048576.0 if self.path.is_file() else 0.0
        tgt = int(DEFAULT_BOOKS_CONFIG["capacity_target_books"])
        per_book = (n_post / books) if books else 0.0
        return {
            "books": books, "chunks": int(b[2] or 0), "chars": int(b[1] or 0), "tokens": int(b[3] or 0),
            "terms": int(n_terms or 0), "postings": int(n_post or 0),
            "avg_chunks_per_book": round(int(b[2] or 0) / books, 2) if books else 0.0,
            "avg_chars_per_book": int((int(b[1] or 0) / books)) if books else 0,
            "profile_terms": self.profile_terms, "candidates": self.candidates,
            "index_path": str(self.path), "index_size_mb": round(size_mb, 2),
            "capacity_target_books": tgt,
            "projected_postings_at_target": int(per_book * tgt),
            "projected_index_mb_at_target": round(size_mb * (tgt / books), 1) if books else 0.0,
        }

    def search(self, query: str, top_k: Optional[int] = None, candidates: Optional[int] = None) -> list[dict]:
        """两阶段检索：书级画像倒排粗筛 → 候选书内块级 BM25 精排。返回与 longdoc.search 同构的结果。"""
        q = str(query or "").strip()
        if not q:
            return []
        raw_toks = ld.tokenize(q)
        if not raw_toks:
            return []
        q_toks = [t for t in raw_toks if t not in _STOP_TERMS] or raw_toks
        q_counts = Counter(q_toks)
        q_terms = list(q_counts.keys())
        k_final = max(1, int(top_k or self.top_k))
        cand_n = max(1, int(candidates or self.candidates))
        conn = self._connect()
        try:
            tot = conn.execute("SELECT COUNT(*), COALESCE(SUM(chunks),0) FROM books").fetchone()
            n_books = int(tot[0] or 0)
            if not n_books:
                return []
            n_chunks = int(tot[1] or 0) or 1
            ph = ",".join("?" * len(q_terms))
            df_map = dict(conn.execute(f"SELECT term, df FROM terms WHERE term IN ({ph})", q_terms).fetchall())
            postings = conn.execute(
                f"SELECT term, book_id, tf FROM book_terms WHERE term IN ({ph})", q_terms).fetchall()
            # 阶段 1：书级打分（tf 饱和 + idf）
            book_score: dict[str, float] = defaultdict(float)
            for term, book_id, tf in postings:
                df = max(0, int(df_map.get(term, 0)))
                idf = math.log(1.0 + (n_books - df + 0.5) / (df + 0.5))
                book_score[book_id] += idf * (tf / (tf + 1.5)) * (q_counts[term] ** 0.5)
            # 标题兜底（画像未命名的专有名词）
            if len(book_score) < cand_n:
                q_low = q.lower()
                for row in conn.execute("SELECT book_id, title FROM books"):
                    bid, title = row[0], str(row[1] or "")
                    tl = title.lower()
                    if any(t in tl for t in q_terms) or (len(q_low) >= 2 and q_low in tl):
                        book_score.setdefault(bid, 0.05)
            if not book_score:
                return []
            ranked = sorted(book_score.items(), key=lambda kv: (-kv[1], kv[0]))[:cand_n]
            cand_ids = [b for b, _ in ranked]
            ph2 = ",".join("?" * len(cand_ids))
            rows = conn.execute(
                f"SELECT book_id, idx, section, page, text, dl FROM chunks WHERE book_id IN ({ph2})",
                cand_ids).fetchall()
            titles = dict(conn.execute(
                f"SELECT book_id, title FROM books WHERE book_id IN ({ph2})", cand_ids).fetchall())
        finally:
            conn.close()
        if not rows:
            return []
        # 阶段 2：候选书内块级 BM25
        avgdl = sum(int(r[5] or 1) for r in rows) / max(1, len(rows))
        k1, b = 1.5, 0.75
        q_lower = q.lower()
        scored: list[tuple[float, dict]] = []
        for book_id, idx, section, page, text, dl in rows:
            toks = ld.tokenize(text)
            dl2 = len(toks) or int(dl or 1) or 1
            tf = Counter(t for t in toks if t in q_counts)
            if not tf:
                continue
            bm25 = 0.0
            for term, f in tf.items():
                df = max(0, int(df_map.get(term, 0)))
                idf = math.log(1.0 + (n_chunks - df + 0.5) / (df + 0.5))
                denom = f + k1 * (1.0 - b + b * dl2 / max(1.0, avgdl))
                bm25 += idf * f * (k1 + 1.0) / denom * (1.0 + 0.2 * (q_counts[term] - 1))
            if len(q_lower) >= 2:
                cnt = str(text).lower().count(q_lower)
                if cnt:
                    bm25 += 2.5 * math.log1p(cnt)
            if bm25 <= 0:
                continue
            title = titles.get(book_id, book_id)
            scored.append((bm25, {
                "score": round(float(bm25), 4), "bm25": round(float(bm25), 4), "vector": 0.0,
                "retrieval_mode": "book-bm25",
                "doc_id": book_id, "title": title,
                "chunk_id": f"{book_id}#{idx}", "chunk_index": int(idx),
                "section": section or "", "page": int(page or 1), "text": text,
                "book_score": round(float(book_score.get(book_id, 0.0)), 4),
            }))
        scored.sort(key=lambda x: (-x[0], x[1]["doc_id"], x[1]["chunk_index"]))
        return [r for _, r in scored[:k_final]]


# ---------------------------------------------------------------------------- 带引用问答
def answer(question: str, index: BookIndex, *, llm=None, top_k: Optional[int] = None,
           max_context_chars: Optional[int] = None, model: Optional[str] = None,
           max_tokens: Optional[int] = 1024) -> dict:
    """书库检索 + 带引用回答（离线抽取式 / 有 llm 时用大模型改写），结构与 longdoc.answer 一致。"""
    question = str(question or "").strip()
    if not question:
        raise BookError("问题不能为空")
    results = index.search(question, top_k=top_k or index.top_k)
    if not results:
        return {"question": question, "answer": "在书库中没有检索到相关内容。", "citations": [],
                "mode": "empty", "used_chunks": 0, "tokens_estimated": ld.estimate_tokens(question)}
    max_chars = int(max_context_chars or index.max_context_chars or 6000)
    context, used = ld.build_context(results, max_chars=max_chars)
    messages = [
        {"role": "system", "content": (
            "你是严谨的书库阅读助手。只能依据给出的书籍片段回答，不得编造。"
            "每条结论后用 [编号] 标注来源；片段不足时明确说明缺少哪些信息。用与用户问题相同的语言回答。")},
        {"role": "user", "content": f"【书籍片段】\n{context}\n\n【问题】\n{question}"},
    ]
    mode = "extractive"
    warning = ""
    text = ""
    if llm is not None:
        try:
            text = ld._llm_text(llm, messages, model=model, max_tokens=max_tokens)
            mode = "llm"
        except Exception as exc:
            warning = f"LLM 调用失败，已回退抽取式回答: {type(exc).__name__}: {exc}"
    if not text:
        text = ld._extractive_answer(question, used)
    return {
        "question": question, "answer": text, "citations": ld.citations_of(used),
        "mode": mode, "warning": warning, "used_chunks": len(used),
        "context_chars": len(context),
        "tokens_estimated": ld.estimate_tokens(context) + ld.estimate_tokens(question),
        "books": sorted({r.get("title", "") for r in used}),
    }