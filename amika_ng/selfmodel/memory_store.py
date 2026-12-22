"""NumPy 长期记忆主核：SQLite + FTS5 + NumPy 向量召回，兼含对话历史 / 会议记录 / 术语库。

由 ``amika_ng.memory`` 整体并入 ``amika_ng.selfmodel``；向量构建、归一化、序列化与检索打分均由 NumPy 完成，
SQLite / FTS5 继续使用 Python 标准库，不需要任何第三方服务或网络。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class HashingEmbedder:
    """本地哈希向量嵌入（词 + 字符 2/3-gram），NumPy 实现，用于无需模型的粗略语义/字面召回。

    它不懂真正的语义，但跨中英俄做关键词/近似表述召回已经够用；
    真正部署时可换成 bge-small-zh（CPU）等本地嵌入模型。
    """

    def __init__(self, dim: int = 256):
        if dim <= 0:
            raise ValueError("dim must be > 0")
        self.dim = int(dim)

    def _features(self, text: str) -> Iterable[tuple[str, float]]:
        low = (text or "").lower()
        for m in re.finditer(r"[a-z0-9_]+", low):
            yield m.group(0), 1.0
        for m in re.finditer(r"[\u4e00-\u9fff\u3040-\u30ff\u0400-\u04ff]", low):
            yield m.group(0), 0.4
        compact = re.sub(r"\s+", " ", low).strip()
        for n in (2, 3):
            if len(compact) >= n:
                for i in range(len(compact) - n + 1):
                    gram = compact[i:i + n]
                    if gram.strip():
                        yield "g:" + gram, 0.6

    def embed_array(self, text: str) -> np.ndarray:
        """返回 L2 归一化的 float32 NumPy 向量。"""
        vec = np.zeros(self.dim, dtype=np.float32)
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "little")
            idx = value % self.dim
            sign = np.float32(1.0 if (value >> 32) & 1 else -1.0)
            vec[idx] += sign * np.float32(weight)
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= np.float32(norm)
        return vec

    def embed(self, text: str) -> list[float]:
        return self.embed_array(text).tolist()

    def embed_batch(self, texts: Iterable[str]) -> np.ndarray:
        """批量嵌入为 (N, dim) float32 矩阵；空输入返回 (0, dim)。"""
        rows = [self.embed_array(t) for t in texts]
        if not rows:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack(rows, axis=0)

    def to_blob(self, text: str) -> bytes:
        return np.asarray(self.embed_array(text), dtype="<f4").tobytes()

    @staticmethod
    def blob_to_array(blob: Optional[bytes]) -> np.ndarray:
        if not blob:
            return np.zeros((0,), dtype=np.float32)
        count = len(blob) // 4
        if count <= 0:
            return np.zeros((0,), dtype=np.float32)
        return np.frombuffer(blob[:count * 4], dtype="<f4").astype(np.float32, copy=True)

    @classmethod
    def blob_to_vec(cls, blob: Optional[bytes]) -> list[float]:
        return cls.blob_to_array(blob).tolist()

    @staticmethod
    def cosine(a: Any, b: Any) -> float:
        """兼容旧接口：按较短长度做点积（用于已归一化的嵌入向量）。"""
        av = np.asarray(a if a is not None else [], dtype=np.float32).reshape(-1)
        bv = np.asarray(b if b is not None else [], dtype=np.float32).reshape(-1)
        n = min(av.size, bv.size)
        if n <= 0:
            return 0.0
        return float(np.dot(av[:n], bv[:n]))

    @staticmethod
    def vector_scores(query: Any, matrix: np.ndarray) -> np.ndarray:
        """查询向量 (D,) 与批量向量矩阵 (N, D) 的 NumPy 点积得分。"""
        q = np.asarray(query, dtype=np.float32).reshape(-1)
        m = np.asarray(matrix, dtype=np.float32)
        if m.ndim != 2 or m.shape[0] == 0 or q.size == 0 or m.shape[1] == 0:
            return np.zeros((m.shape[0] if m.ndim == 2 else 0,), dtype=np.float32)
        n = min(q.size, m.shape[1])
        return m[:, :n] @ q[:n]


def _split_tags(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    if not value:
        return []
    return [t.strip() for t in re.split(r"[,，;；]", str(value)) if t.strip()]


class MemoryStore:
    def __init__(self, db_path: str | Path, embedder: Optional[HashingEmbedder] = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder or HashingEmbedder()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._init_schema()

    # ------------------------------------------------------------------ 建表
    def _init_schema(self) -> None:
        cur = self._conn
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL DEFAULT 'note',
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '',
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                embedding BLOB
            );
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                meta TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS glossary (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term TEXT NOT NULL,
                translation TEXT NOT NULL,
                lang TEXT NOT NULL DEFAULT '*',
                updated_at TEXT NOT NULL,
                UNIQUE(term, lang)
            );
            CREATE TABLE IF NOT EXISTS meetings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                source_lang TEXT NOT NULL DEFAULT 'auto',
                target_lang TEXT NOT NULL DEFAULT 'zh-CN',
                mode TEXT NOT NULL DEFAULT 'standard',
                status TEXT NOT NULL DEFAULT 'active',
                minutes_json TEXT,
                audio_path TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS meeting_segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                t_start REAL NOT NULL DEFAULT 0,
                t_end REAL NOT NULL DEFAULT 0,
                speaker TEXT NOT NULL DEFAULT '',
                source_lang TEXT NOT NULL DEFAULT '',
                source_text TEXT NOT NULL,
                translated_text TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 1.0,
                uncertain INTEGER NOT NULL DEFAULT 0,
                corrected INTEGER NOT NULL DEFAULT 0,
                important INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(meeting_id, seq)
            );
            """
        )
        # FTS5 需要较新的 SQLite（3.34+ 才有 trigram 分词器）；不可用时自动退回 LIKE 检索
        self.fts_enabled = False
        try:
            cur.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts "
                "USING fts5(title, content, tokenize='trigram')"
            )
            self.fts_enabled = True
        except sqlite3.OperationalError:
            self.fts_enabled = False
        cur.commit()

    # ------------------------------------------------------------------ 记忆 CRUD
    def add_memory(self, content: str, *, title: str = "", kind: str = "note",
                   source: str = "", tags: Any = None) -> int:
        content = (content or "").strip()
        if not content:
            raise ValueError("记忆内容不能为空")
        now = utcnow()
        tags_text = ",".join(_split_tags(tags))
        blob = self.embedder.to_blob(f"{title}\n{content}")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO memories(kind,title,content,source,tags,archived,created_at,updated_at,embedding) "
                "VALUES(?,?,?,?,?,0,?,?,?)",
                (kind or "note", title or "", content, source or "", tags_text, now, now, blob),
            )
            mem_id = int(cur.lastrowid)
            if self.fts_enabled:
                self._conn.execute(
                    "INSERT INTO memories_fts(rowid, title, content) VALUES(?,?,?)",
                    (mem_id, title or "", content),
                )
            self._conn.commit()
        return mem_id

    def _row_to_memory(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "title": row["title"],
            "content": row["content"],
            "source": row["source"],
            "tags": _split_tags(row["tags"]),
            "archived": bool(row["archived"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_memory(self, mem_id: int) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(mem_id),)).fetchone()
        return self._row_to_memory(row) if row else None

    def list_memories(self, *, kind: Optional[str] = None, include_archived: bool = False,
                      limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM memories WHERE 1=1"
        params: list[Any] = []
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if not include_archived:
            sql += " AND archived=0"
        sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def update_memory(self, mem_id: int, *, title: Optional[str] = None,
                      content: Optional[str] = None, tags: Any = None,
                      kind: Optional[str] = None, archived: Optional[bool] = None) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(mem_id),)).fetchone()
            if not row:
                return False
            new_title = row["title"] if title is None else title
            new_content = row["content"] if content is None else str(content).strip()
            new_tags = row["tags"] if tags is None else ",".join(_split_tags(tags))
            new_kind = row["kind"] if kind is None else kind
            new_archived = row["archived"] if archived is None else (1 if archived else 0)
            blob = self.embedder.to_blob(f"{new_title}\n{new_content}")
            self._conn.execute(
                "UPDATE memories SET title=?, content=?, tags=?, kind=?, archived=?, updated_at=?, embedding=? "
                "WHERE id=?",
                (new_title, new_content, new_tags, new_kind, new_archived, utcnow(), blob, int(mem_id)),
            )
            if self.fts_enabled:
                self._conn.execute("DELETE FROM memories_fts WHERE rowid=?", (int(mem_id),))
                self._conn.execute(
                    "INSERT INTO memories_fts(rowid, title, content) VALUES(?,?,?)",
                    (int(mem_id), new_title, new_content),
                )
            self._conn.commit()
        return True

    def archive_memory(self, mem_id: int, archived: bool = True) -> bool:
        return self.update_memory(mem_id, archived=archived)

    def delete_memory(self, mem_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (int(mem_id),))
            if self.fts_enabled:
                self._conn.execute("DELETE FROM memories_fts WHERE rowid=?", (int(mem_id),))
            self._conn.commit()
        return cur.rowcount > 0

    def cleanup(self, days: int = 30, *, archived_only: bool = True) -> int:
        """清理早于 days 天的记忆（默认只清已归档的）。"""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat(timespec="seconds")
        sql = "SELECT id FROM memories WHERE updated_at < ?"
        if archived_only:
            sql += " AND archived=1"
        with self._lock:
            ids = [int(r["id"]) for r in self._conn.execute(sql, (cutoff,)).fetchall()]
            for mem_id in ids:
                self._conn.execute("DELETE FROM memories WHERE id=?", (mem_id,))
                if self.fts_enabled:
                    self._conn.execute("DELETE FROM memories_fts WHERE rowid=?", (mem_id,))
            self._conn.commit()
        return len(ids)

    # ------------------------------------------------------------------ 混合检索
    def _fts_ids(self, query: str, limit: int = 50) -> set[int]:
        if not self.fts_enabled or len(query.strip()) < 3:
            return set()
        # trigram 分词器要求每个查询词至少 3 个字符；多词用 AND 连接
        parts = [p for p in re.split(r"\s+", query.strip()) if len(p) >= 3]
        if not parts:
            return set()
        match = " AND ".join('"' + p.replace('"', '""') + '"' for p in parts)
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? LIMIT ?",
                    (match, int(limit)),
                ).fetchall()
            return {int(r[0]) for r in rows}
        except sqlite3.OperationalError:
            return set()

    def search(self, query: str, *, k: int = 8, kind: Optional[str] = None,
               include_archived: bool = False) -> list[dict]:
        """混合召回：FTS5 字面命中 + 本地向量余弦相似度。返回按 score 降序。"""
        query = (query or "").strip()
        if not query:
            return []
        sql = "SELECT * FROM memories WHERE 1=1"
        params: list[Any] = []
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if not include_archived:
            sql += " AND archived=0"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            fts_hits = self._fts_ids(query)
        # NumPy 批量打分：保留旧版按较短向量长度做点积的兼容语义
        qvec = np.asarray(self.embedder.embed(query), dtype=np.float32)
        vecs = [HashingEmbedder.blob_to_array(row["embedding"]) for row in rows]
        width = max([qvec.size] + [v.size for v in vecs]) if rows else qvec.size
        matrix = np.zeros((len(rows), width), dtype=np.float32)
        for i, vec in enumerate(vecs):
            if vec.size:
                matrix[i, :vec.size] = vec
        vec_scores = HashingEmbedder.vector_scores(qvec, matrix)
        qlow = query.lower()
        scored: list[dict] = []
        for i, row in enumerate(rows):
            mem = self._row_to_memory(row)
            vec_score = float(vec_scores[i])
            text = f"{mem['title']}\n{mem['content']}".lower()
            substr = 1.0 if qlow in text else 0.0
            fts = int(row["id"]) in fts_hits
            score = 0.65 * max(vec_score, 0.0) + (0.35 if fts else 0.0) + 0.15 * substr
            if score <= 0:
                continue
            mem.update({
                "score": round(score, 4),
                "vector_score": round(vec_score, 4),
                "fts_match": bool(fts or substr),
            })
            scored.append(mem)
        scored.sort(key=lambda m: (m["score"], m["updated_at"]), reverse=True)
        return scored[:max(1, int(k))]

    # ------------------------------------------------------------------ 对话历史
    def add_message(self, role: str, content: str, meta: Optional[dict] = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO conversations(role, content, created_at, meta) VALUES(?,?,?,?)",
                (role, content, utcnow(), json.dumps(meta or {}, ensure_ascii=False)),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def list_messages(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM conversations ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        out = []
        for r in reversed(rows):
            try:
                meta = json.loads(r["meta"] or "{}")
            except Exception:
                meta = {}
            out.append({"id": r["id"], "role": r["role"], "content": r["content"],
                        "created_at": r["created_at"], "meta": meta})
        return out

    # ------------------------------------------------------------------ 术语库
    def upsert_term(self, term: str, translation: str, lang: str = "*") -> None:
        term = (term or "").strip()
        translation = (translation or "").strip()
        if not term or not translation:
            raise ValueError("术语和译文都不能为空")
        with self._lock:
            self._conn.execute(
                "INSERT INTO glossary(term, translation, lang, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(term, lang) DO UPDATE SET translation=excluded.translation, updated_at=excluded.updated_at",
                (term, translation, lang or "*", utcnow()),
            )
            self._conn.commit()

    def list_terms(self, lang: Optional[str] = None) -> list[dict]:
        with self._lock:
            if lang:
                rows = self._conn.execute(
                    "SELECT term, translation, lang, updated_at FROM glossary "
                    "WHERE lang=? OR lang='*' OR lang='' ORDER BY length(term) DESC",
                    (lang,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT term, translation, lang, updated_at FROM glossary ORDER BY length(term) DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_term(self, term: str, lang: Optional[str] = None) -> bool:
        with self._lock:
            if lang:
                cur = self._conn.execute("DELETE FROM glossary WHERE term=? AND lang=?", (term, lang))
            else:
                cur = self._conn.execute("DELETE FROM glossary WHERE term=?", (term,))
            self._conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------ 会议记录
    def create_meeting(self, title: str, *, source_lang: str = "auto", target_lang: str = "zh-CN",
                       mode: str = "standard", started_at: Optional[str] = None) -> str:
        meeting_id = "mtg-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        now = utcnow()
        with self._lock:
            self._conn.execute(
                "INSERT INTO meetings(id,title,started_at,source_lang,target_lang,mode,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (meeting_id, title or "Meeting", started_at or now, source_lang or "auto",
                 target_lang or "zh-CN", mode or "standard", "active", now),
            )
            self._conn.commit()
        return meeting_id

    def add_segment(self, meeting_id: str, seq: int, *, t_start: float = 0.0, t_end: float = 0.0,
                    speaker: str = "", source_lang: str = "", source_text: str = "",
                    translated_text: str = "", confidence: float = 1.0,
                    uncertain: bool = False, corrected: bool = False,
                    important: bool = False) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meeting_segments(meeting_id,seq,t_start,t_end,speaker,source_lang,source_text,"
                "translated_text,confidence,uncertain,corrected,important,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(meeting_id, seq) DO UPDATE SET t_start=excluded.t_start, t_end=excluded.t_end, "
                "speaker=excluded.speaker, source_lang=excluded.source_lang, source_text=excluded.source_text, "
                "translated_text=excluded.translated_text, confidence=excluded.confidence, "
                "uncertain=excluded.uncertain, corrected=excluded.corrected, important=excluded.important",
                (meeting_id, int(seq), float(t_start), float(t_end), speaker or "", source_lang or "",
                 source_text or "", translated_text or "", float(confidence), int(bool(uncertain)),
                 int(bool(corrected)), int(bool(important)), utcnow()),
            )
            self._conn.commit()

    def update_segment(self, meeting_id: str, seq: int, **fields) -> bool:
        allowed = {"t_start", "t_end", "speaker", "source_lang", "source_text", "translated_text",
                   "confidence", "uncertain", "corrected", "important"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        if "uncertain" in updates:
            updates["uncertain"] = int(bool(updates["uncertain"]))
        if "corrected" in updates:
            updates["corrected"] = int(bool(updates["corrected"]))
        if "important" in updates:
            updates["important"] = int(bool(updates["important"]))
        cols = ", ".join(f"{k}=?" for k in updates)
        params = list(updates.values()) + [meeting_id, int(seq)]
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE meeting_segments SET {cols} WHERE meeting_id=? AND seq=?", params
            )
            self._conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _segment_row(row: sqlite3.Row) -> dict:
        return {
            "seq": row["seq"],
            "t_start": row["t_start"],
            "t_end": row["t_end"],
            "speaker": row["speaker"],
            "source_lang": row["source_lang"],
            "source_text": row["source_text"],
            "translated_text": row["translated_text"],
            "confidence": row["confidence"],
            "uncertain": bool(row["uncertain"]),
            "corrected": bool(row["corrected"]),
            "important": bool(row["important"]),
        }

    def get_meeting(self, meeting_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
            if not row:
                return None
            seg_rows = self._conn.execute(
                "SELECT * FROM meeting_segments WHERE meeting_id=? ORDER BY seq", (meeting_id,)
            ).fetchall()
        minutes = None
        if row["minutes_json"]:
            try:
                minutes = json.loads(row["minutes_json"])
            except Exception:
                minutes = None
        return {
            "id": row["id"],
            "title": row["title"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "source_lang": row["source_lang"],
            "target_lang": row["target_lang"],
            "mode": row["mode"],
            "status": row["status"],
            "audio_path": row["audio_path"],
            "minutes": minutes,
            "segments": [self._segment_row(r) for r in seg_rows],
        }

    def list_meetings(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM meeting_segments s WHERE s.meeting_id=m.id) AS seg_count "
                "FROM meetings m ORDER BY started_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [{
            "id": r["id"], "title": r["title"], "started_at": r["started_at"],
            "ended_at": r["ended_at"], "source_lang": r["source_lang"],
            "target_lang": r["target_lang"], "mode": r["mode"], "status": r["status"],
            "segments": r["seg_count"],
        } for r in rows]

    def finalize_meeting(self, meeting_id: str, minutes: Optional[dict] = None,
                         ended_at: Optional[str] = None) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE meetings SET ended_at=?, status='done', minutes_json=? WHERE id=?",
                (ended_at or utcnow(),
                 json.dumps(minutes, ensure_ascii=False) if minutes is not None else None,
                 meeting_id),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def set_meeting_minutes(self, meeting_id: str, minutes: dict) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE meetings SET minutes_json=? WHERE id=?",
                (json.dumps(minutes, ensure_ascii=False), meeting_id),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def search_meeting_segments(self, query: str, *, k: int = 8,
                                meeting_id: Optional[str] = None) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        like = f"%{query}%"
        sql = (
            "SELECT s.*, m.title AS meeting_title, m.started_at AS meeting_started_at "
            "FROM meeting_segments s JOIN meetings m ON m.id=s.meeting_id "
            "WHERE (s.source_text LIKE ? OR s.translated_text LIKE ?)"
        )
        params: list[Any] = [like, like]
        if meeting_id:
            sql += " AND s.meeting_id=?"
            params.append(meeting_id)
        sql += " ORDER BY m.started_at DESC, s.seq LIMIT ?"
        params.append(int(k))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            item = self._segment_row(r)
            item.update({
                "meeting_id": r["meeting_id"],
                "meeting_title": r["meeting_title"],
                "meeting_started_at": r["meeting_started_at"],
            })
            out.append(item)
        return out

    # ------------------------------------------------------------------ 关闭
    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except Exception:
                pass

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()