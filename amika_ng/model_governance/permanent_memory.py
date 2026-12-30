# -*- coding: utf-8 -*-
"""青龙模型永久记忆（持久化、可审计、跨模型版本可迁移；纯标准库实现）。

定位（2026-12-31 文献调研后落地，clean-room 自研，不复制第三方源码）：
- 永久记忆不是权重，也不伪装成权重原生能力；它是模型外部的耐久记忆层：
  SQLite 落盘 + 校验和审计链 + 版本化快照，模型升级/回滚/重启后记忆不丢；
- 记忆分层：identity（身份/边界）、preference（偏好）、semantic（事实）、
  procedural（做法/技能）、episodic（事件/经历）；
- 写入去重与冲突：同 key 的新事实会 supersede 旧版本并保留 valid_from/valid_to，
  支持“按时间点回看”和完整历史，不直接覆盖删除；
- 检索：中文二元组/英文词项的词法打分 + 重要度 + 置信度 + 新近度 + 访问强化；
- 固化：反复使用或高重要度的 episodic 可提升为 semantic；低价值陈旧 episodic 归档；
- 迁移：export_snapshot/import_snapshot 携带 schema、digest、model_version，
  可在自研模型晋级或回滚时整体带走，不依赖某个权重文件。

真实边界：这是记忆存储/检索/治理代码与受控自测，不是“模型已永久记住”的声明；
真实效果必须在评测集上跑出报告。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1
LAYERS = ("identity", "preference", "semantic", "procedural", "episodic")
ACTIVE = "active"
SUPERSEDED = "superseded"
ARCHIVED = "archived"
VALID_STATUSES = (ACTIVE, SUPERSEDED, ARCHIVED)

_ASCII_WORD_RE = re.compile(r"[a-z0-9_]+")
_CJK_RE = re.compile(r"[\u3400-\u9fff]+")


def normalize_text(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).strip().lower()
    return re.sub(r"\s+", " ", s)


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def _tokens(text: str) -> set[str]:
    s = normalize_text(text)
    out: set[str] = set(_ASCII_WORD_RE.findall(s))
    for seg in _CJK_RE.findall(s):
        if len(seg) == 1:
            out.add(seg)
        else:
            out.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return out


def _checksum(rec: dict) -> str:
    meta = rec.get("metadata")
    if meta is None:
        meta = {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    meta_s = json.dumps(meta, ensure_ascii=False, sort_keys=True)
    payload_parts = []
    for k in (
        "id", "layer", "key", "content_hash", "source", "confidence",
        "importance", "created_at", "valid_from", "valid_to", "status",
        "model_version",
    ):
        payload_parts.append(str(rec.get(k, "")))
    payload_parts.append(meta_s)
    return hashlib.sha256("|".join(payload_parts).encode("utf-8")).hexdigest()


def _now(now: float | None) -> float:
    return float(time.time() if now is None else now)


def _row_to_dict(row: sqlite3.Row) -> dict:
    d = {k: row[k] for k in row.keys()}
    try:
        d["metadata"] = json.loads(d.get("metadata") or "{}")
    except Exception:
        d["metadata"] = {}
    return d


class PermanentMemory:
    """SQLite 永久记忆库。线程安全，可多进程读（WAL），写由 SQLite 事务保护。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), check_same_thread=False, timeout=30.0,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._init_schema()

    def _init_schema(self):
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                layer TEXT NOT NULL,
                key TEXT,
                content TEXT NOT NULL,
                norm_content TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0.7,
                importance REAL NOT NULL DEFAULT 0.5,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                valid_from REAL NOT NULL,
                valid_to REAL,
                last_accessed_at REAL,
                access_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                model_version TEXT NOT NULL DEFAULT '',
                metadata TEXT NOT NULL DEFAULT '{}',
                checksum TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mem_key ON memories(key, status);
            CREATE INDEX IF NOT EXISTS idx_mem_layer ON memories(layer, status);
            CREATE INDEX IF NOT EXISTS idx_mem_hash ON memories(content_hash);
            CREATE TABLE IF NOT EXISTS memory_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                event TEXT NOT NULL,
                memory_id TEXT,
                key TEXT,
                detail TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS meta (
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL
            );
            """
        )
        self._conn.execute(
            "INSERT OR IGNORE INTO meta(k, v) VALUES('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _meta_get(self, k: str, default: str = "") -> str:
        row = self._conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row["v"] if row else default

    def _meta_set(self, k: str, v: str):
        self._conn.execute(
            "INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (k, str(v)),
        )

    def set_model_version(self, version: str):
        """标记当前模型版本；仅写入元数据，升级/回滚不删除任何记忆。"""
        with self._lock:
            self._meta_set("model_version", str(version or ""))

    def model_version(self) -> str:
        with self._lock:
            return self._meta_get("model_version", "")

    def _event(self, event: str, memory_id: str | None, key: str | None,
               detail: dict | None = None, now: float | None = None):
        self._conn.execute(
            "INSERT INTO memory_events(ts, event, memory_id, key, detail) VALUES(?,?,?,?,?)",
            (_now(now), event, memory_id, key,
             json.dumps(detail or {}, ensure_ascii=False)),
        )

    def _record(self, **kw) -> dict:
        rec = {
            "id": kw.get("id") or ("mem_" + uuid.uuid4().hex[:16]),
            "layer": kw["layer"],
            "key": kw.get("key"),
            "content": str(kw["content"]).strip(),
            "norm_content": normalize_text(kw["content"]),
            "content_hash": content_hash(kw["content"]),
            "source": str(kw.get("source") or ""),
            "confidence": float(kw.get("confidence", 0.7)),
            "importance": float(kw.get("importance", 0.5)),
            "created_at": float(kw["created_at"]),
            "updated_at": float(kw.get("updated_at", kw["created_at"])),
            "valid_from": float(kw.get("valid_from", kw["created_at"])),
            "valid_to": kw.get("valid_to"),
            "last_accessed_at": kw.get("last_accessed_at"),
            "access_count": int(kw.get("access_count", 0)),
            "status": kw.get("status", ACTIVE),
            "model_version": str(kw.get("model_version") or ""),
            "metadata": kw.get("metadata") or {},
        }
        if rec["valid_to"] is not None:
            rec["valid_to"] = float(rec["valid_to"])
        if rec["last_accessed_at"] is not None:
            rec["last_accessed_at"] = float(rec["last_accessed_at"])
        rec["checksum"] = _checksum(rec)
        return rec

    def _insert(self, rec: dict):
        self._conn.execute(
            """INSERT INTO memories(
                id, layer, key, content, norm_content, content_hash, source,
                confidence, importance, created_at, updated_at, valid_from,
                valid_to, last_accessed_at, access_count, status, model_version,
                metadata, checksum
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rec["id"], rec["layer"], rec["key"], rec["content"],
                rec["norm_content"], rec["content_hash"], rec["source"],
                rec["confidence"], rec["importance"], rec["created_at"],
                rec["updated_at"], rec["valid_from"], rec["valid_to"],
                rec["last_accessed_at"], rec["access_count"], rec["status"],
                rec["model_version"],
                json.dumps(rec["metadata"], ensure_ascii=False, sort_keys=True),
                rec["checksum"],
            ),
        )

    def _validate_layer(self, layer: str):
        if layer not in LAYERS:
            raise ValueError(f"invalid layer: {layer}; expected one of {LAYERS}")

    def remember(self, content: str, *, layer: str = "episodic", key: str | None = None,
                 source: str = "", importance: float = 0.5, confidence: float = 0.7,
                 now: float | None = None, metadata: dict | None = None,
                 model_version: str | None = None) -> dict:
        """写入一条记忆；返回 {action, id, record, superseded_ids}。"""
        self._validate_layer(layer)
        text = str(content or "").strip()
        if not text:
            raise ValueError("content is required")
        ts = _now(now)
        key = str(key).strip() if key else None
        mv = self.model_version() if model_version is None else str(model_version or "")
        meta = dict(metadata or {})
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                superseded: list[str] = []
                if key:
                    old_rows = self._conn.execute(
                        "SELECT * FROM memories WHERE key=? AND status=? ORDER BY valid_from DESC",
                        (key, ACTIVE),
                    ).fetchall()
                    for old in old_rows:
                        if old["norm_content"] == normalize_text(text) and old["layer"] == layer:
                            self._reinforce_row(old, ts, importance, confidence, event="reinforce")
                            self._conn.execute("COMMIT")
                            return {"action": "reinforced", "id": old["id"],
                                    "record": self._get_by_id_no_lock(old["id"]),
                                    "superseded_ids": []}
                        if old["norm_content"] == normalize_text(text) and old["layer"] != layer:
                            self._conn.execute(
                                "UPDATE memories SET layer=?, updated_at=?, checksum=? WHERE id=?",
                                (layer, ts, self._calc_checksum_by_row(old, layer=layer,
                                                                       updated_at=ts), old["id"]),
                            )
                            self._event("relayer", old["id"], key, {"from": old["layer"], "to": layer}, ts)
                            self._conn.execute("COMMIT")
                            return {"action": "updated", "id": old["id"],
                                    "record": self._get_by_id_no_lock(old["id"]),
                                    "superseded_ids": []}
                        self._conn.execute(
                            "UPDATE memories SET status=?, valid_to=?, updated_at=?, checksum=? WHERE id=?",
                            (SUPERSEDED, ts, ts,
                             self._calc_checksum_by_row(old, status=SUPERSEDED, valid_to=ts, updated_at=ts),
                             old["id"]),
                        )
                        superseded.append(old["id"])
                    if superseded:
                        self._event("supersede", superseded[0], key,
                                    {"superseded_ids": superseded, "new_content_hash": content_hash(text)}, ts)
                else:
                    dup = self._conn.execute(
                        "SELECT * FROM memories WHERE norm_content=? AND layer=? AND status=? "
                        "ORDER BY created_at ASC LIMIT 1",
                        (normalize_text(text), layer, ACTIVE),
                    ).fetchone()
                    if dup is not None:
                        self._reinforce_row(dup, ts, importance, confidence, event="reinforce")
                        self._conn.execute("COMMIT")
                        return {"action": "reinforced", "id": dup["id"],
                                "record": self._get_by_id_no_lock(dup["id"]),
                                "superseded_ids": []}
                rec = self._record(
                    layer=layer, key=key, content=text, source=source,
                    confidence=confidence, importance=importance, created_at=ts,
                    updated_at=ts, valid_from=ts, status=ACTIVE,
                    model_version=mv, metadata=meta,
                )
                self._insert(rec)
                self._event("add", rec["id"], key,
                            {"layer": layer, "superseded": superseded}, ts)
                self._conn.execute("COMMIT")
                return {"action": "add", "id": rec["id"], "record": rec,
                        "superseded_ids": superseded}
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _reinforce_row(self, row: sqlite3.Row, ts: float, importance: float,
                       confidence: float, event: str = "reinforce"):
        new_imp = max(float(row["importance"]), float(importance))
        new_conf = max(float(row["confidence"]), float(confidence))
        new_cnt = int(row["access_count"]) + 1
        rec = dict(row)
        rec["importance"] = new_imp
        rec["confidence"] = new_conf
        rec["access_count"] = new_cnt
        rec["updated_at"] = ts
        rec["last_accessed_at"] = ts
        rec["metadata"] = json.loads(row["metadata"] or "{}")
        rec["checksum"] = _checksum(rec)
        self._conn.execute(
            """UPDATE memories SET importance=?, confidence=?, access_count=?,
               updated_at=?, last_accessed_at=?, checksum=? WHERE id=?""",
            (new_imp, new_conf, new_cnt, ts, ts, rec["checksum"], row["id"]),
        )
        self._event(event, row["id"], row["key"], {"access_count": new_cnt}, ts)

    def _calc_checksum_by_row(self, row: sqlite3.Row, **override) -> str:
        rec = dict(row)
        rec["metadata"] = json.loads(row["metadata"] or "{}")
        rec.update(override)
        return _checksum(rec)

    def _get_by_id_no_lock(self, mid: str) -> dict | None:
        row = self._conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        return _row_to_dict(row) if row else None

    def get(self, identifier: str, *, as_of: float | None = None) -> dict | None:
        """按 id 或 key 取记忆；as_of 指定时间点时返回当时有效版本。"""
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id=?", (str(identifier),)).fetchone()
            if row is not None and as_of is None:
                return _row_to_dict(row)
            if as_of is not None:
                row = self._conn.execute(
                    "SELECT * FROM memories WHERE (id=? OR key=?) AND valid_from<=? "
                    "AND (valid_to IS NULL OR valid_to>?) ORDER BY valid_from DESC LIMIT 1",
                    (str(identifier), str(identifier), float(as_of), float(as_of)),
                ).fetchone()
                return _row_to_dict(row) if row else None
            row = self._conn.execute(
                "SELECT * FROM memories WHERE key=? AND status=? ORDER BY valid_from DESC LIMIT 1",
                (str(identifier), ACTIVE),
            ).fetchone()
            return _row_to_dict(row) if row else None

    def history(self, key: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE key=? ORDER BY valid_from ASC", (str(key),)
            ).fetchall()
            return [_row_to_dict(r) for r in rows]

    def list(self, *, layer: str | None = None, status: str = ACTIVE,
             limit: int = 100, offset: int = 0) -> list[dict]:
        with self._lock:
            if layer:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE layer=? AND status=? ORDER BY updated_at DESC "
                    "LIMIT ? OFFSET ?", (layer, status, int(limit), int(offset)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE status=? ORDER BY updated_at DESC "
                    "LIMIT ? OFFSET ?", (status, int(limit), int(offset)),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]

    def recall(self, query: str = "", *, k: int = 8,
               layers: Iterable[str] | None = None, as_of: float | None = None,
               update_access: bool = True, now: float | None = None) -> list[dict]:
        """词法+重要度+置信度+新近度+访问强化的混合召回。"""
        ts = _now(now)
        q = str(query or "").strip()
        q_tokens = _tokens(q)
        layer_set = set(layers) if layers else None
        if layer_set:
            for l in layer_set:
                self._validate_layer(l)
        with self._lock:
            if as_of is not None:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE status!=? AND valid_from<=? "
                    "AND (valid_to IS NULL OR valid_to>?)",
                    (ARCHIVED, float(as_of), float(as_of)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE status=?", (ACTIVE,)
                ).fetchall()
            scored: list[tuple[float, dict]] = []
            for row in rows:
                if layer_set and row["layer"] not in layer_set:
                    continue
                d = _row_to_dict(row)
                hit_tokens = _tokens(d["content"] + " " + (d["key"] or ""))
                if q_tokens:
                    inter = len(q_tokens & hit_tokens)
                    if inter == 0:
                        continue
                    lexical = inter / math.sqrt(max(1, len(q_tokens)) * max(1, len(hit_tokens)))
                    if q.lower() in d["content"].lower():
                        lexical = min(1.0, lexical + 0.15)
                else:
                    lexical = 1.0
                age_days = max(0.0, (ts - float(d["valid_from"])) / 86400.0)
                recency = math.exp(-age_days / 180.0)
                access = math.log1p(int(d.get("access_count") or 0)) / 5.0
                score = (1.0 * lexical + 0.30 * float(d["importance"])
                         + 0.20 * float(d["confidence"]) + 0.10 * recency
                         + 0.05 * min(1.0, access))
                d["score"] = round(float(score), 6)
                d["why"] = {"lexical": round(float(lexical), 4),
                            "importance": round(float(d["importance"]), 4),
                            "confidence": round(float(d["confidence"]), 4),
                            "recency": round(float(recency), 4),
                            "access": int(d.get("access_count") or 0)}
                scored.append((score, d))
            scored.sort(key=lambda x: (x[0], x[1]["importance"], x[1]["updated_at"]), reverse=True)
            top = [d for _, d in scored[: max(1, int(k))]]
            if update_access and top:
                for d in top:
                    d["access_count"] = int(d.get("access_count") or 0) + 1
                    d["last_accessed_at"] = ts
                    self._conn.execute(
                        "UPDATE memories SET access_count=?, last_accessed_at=? WHERE id=?",
                        (d["access_count"], ts, d["id"]),
                    )
            return top

    def build_context(self, query: str, *, max_chars: int = 1800, k: int = 8,
                      layers: Iterable[str] | None = None,
                      now: float | None = None) -> str:
        """生成可注入提示词的永久记忆上下文块；超预算截断，绝不注入已废止版本。"""
        hits = self.recall(query, k=k, layers=layers, now=now)
        if not hits:
            return ""
        header = ("【永久记忆检索】以下为长期记忆（按相关度排序），仅作事实参考；"
                  "若与用户当前明确表述或可核验证据冲突，以当前为准。\n")
        lines: list[str] = []
        total = len(header)
        for d in hits:
            line = f"- [{d['layer']}] {d['content']} (key={d.get('key') or '-'}, conf={d['confidence']:.2f})\n"
            if total + len(line) > max_chars:
                if not lines:
                    room = max_chars - total - 12
                    if room > 8:
                        lines.append(line[:room].rstrip() + "…\n")
                break
            lines.append(line)
            total += len(line)
        return header + "".join(lines)

    def consolidate(self, *, now: float | None = None, min_access: int = 2,
                    episodic_min_age_days: float = 0.0, high_importance: float = 0.75,
                    archive_after_days: float = 90.0,
                    low_importance: float = 0.3) -> dict:
        """记忆固化：高价值 episodic -> semantic；陈旧低价值 episodic 归档。"""
        ts = _now(now)
        min_age_s = float(episodic_min_age_days) * 86400.0
        archive_age_s = float(archive_after_days) * 86400.0
        promoted: list[dict] = []
        archived: list[dict] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    "SELECT * FROM memories WHERE layer=? AND status=?",
                    ("episodic", ACTIVE),
                ).fetchall()
                for row in rows:
                    age = ts - float(row["created_at"])
                    if age < min_age_s:
                        continue
                    score = int(row["access_count"]) >= int(min_access) or \
                        float(row["importance"]) >= float(high_importance)
                    if score:
                        dup = self._conn.execute(
                            "SELECT * FROM memories WHERE layer=? AND norm_content=? AND status=? LIMIT 1",
                            ("semantic", row["norm_content"], ACTIVE),
                        ).fetchone()
                        if dup is not None:
                            self._reinforce_row(dup, ts, max(float(dup["importance"]), float(row["importance"])),
                                                max(float(dup["confidence"]), float(row["confidence"])),
                                                event="consolidate_reinforce")
                            new_id = dup["id"]
                        else:
                            rec = self._record(
                                layer="semantic", key=row["key"], content=row["content"],
                                source=f"consolidated:{row['id']}", confidence=row["confidence"],
                                importance=max(float(row["importance"]), 0.7), created_at=ts,
                                updated_at=ts, valid_from=ts, status=ACTIVE,
                                model_version=row["model_version"],
                                metadata={"consolidated_from": row["id"],
                                          "original_created_at": row["created_at"]},
                            )
                            self._insert(rec)
                            new_id = rec["id"]
                        self._conn.execute(
                            "UPDATE memories SET status=?, updated_at=?, checksum=? WHERE id=?",
                            (ARCHIVED, ts, self._calc_checksum_by_row(row, status=ARCHIVED,
                                                                       updated_at=ts), row["id"]),
                        )
                        self._event("consolidate", row["id"], row["key"],
                                    {"promoted_to": new_id, "layer": "semantic"}, ts)
                        promoted.append({"from_id": row["id"], "to_id": new_id,
                                         "content": row["content"][:80]})
                    elif age >= archive_age_s and int(row["access_count"]) <= 1 \
                            and float(row["importance"]) < float(low_importance):
                        self._conn.execute(
                            "UPDATE memories SET status=?, valid_to=?, updated_at=?, checksum=? WHERE id=?",
                            (ARCHIVED, ts, ts, self._calc_checksum_by_row(
                                row, status=ARCHIVED, valid_to=ts, updated_at=ts), row["id"]),
                        )
                        self._event("archive_stale", row["id"], row["key"],
                                    {"age_days": round(age / 86400.0, 1)}, ts)
                        archived.append({"id": row["id"], "content": row["content"][:80]})
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return {"promoted": promoted, "archived": archived,
                "promoted_count": len(promoted), "archived_count": len(archived)}

    def forget(self, identifier: str, *, hard: bool = False,
               now: float | None = None) -> bool:
        """遗忘：默认软归档（保留审计），hard=True 物理删除。"""
        ts = _now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE (id=? OR key=?) AND status=? ORDER BY valid_from DESC LIMIT 1",
                (str(identifier), str(identifier), ACTIVE),
            ).fetchone()
            if row is None:
                row = self._conn.execute(
                    "SELECT * FROM memories WHERE id=? OR key=? ORDER BY valid_from DESC LIMIT 1",
                    (str(identifier), str(identifier)),
                ).fetchone()
            if row is None:
                return False
            if hard:
                self._conn.execute("DELETE FROM memories WHERE id=?", (row["id"],))
                self._event("delete_hard", row["id"], row["key"], {}, ts)
            else:
                self._conn.execute(
                    "UPDATE memories SET status=?, valid_to=?, updated_at=?, checksum=? WHERE id=?",
                    (ARCHIVED, ts, ts, self._calc_checksum_by_row(
                        row, status=ARCHIVED, valid_to=ts, updated_at=ts), row["id"]),
                )
                self._event("archive", row["id"], row["key"], {}, ts)
            return True

    def check_integrity(self) -> dict:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM memories").fetchall()
            bad: list[str] = []
            for row in rows:
                d = _row_to_dict(row)
                if _checksum(d) != row["checksum"]:
                    bad.append(row["id"])
            return {"ok": len(bad) == 0, "checked": len(rows), "bad_ids": bad}

    def export_snapshot(self, path: str | Path) -> dict:
        """导出耐久快照：含记录、事件、schema、digest、model_version。"""
        ts = _now(None)
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(
                "SELECT * FROM memories ORDER BY created_at ASC, id ASC").fetchall()]
            for d in rows:
                try:
                    d["metadata"] = json.loads(d.get("metadata") or "{}")
                except Exception:
                    d["metadata"] = {}
            events = [dict(r) for r in self._conn.execute(
                "SELECT ts, event, memory_id, key, detail FROM memory_events ORDER BY id ASC").fetchall()]
            snapshot = {
                "kind": "amika_permanent_memory_snapshot",
                "schema": SCHEMA_VERSION,
                "exported_at": ts,
                "model_version": self._meta_get("model_version", ""),
                "count": len(rows),
                "records": rows,
                "events": events,
            }
            canonical = json.dumps(snapshot["records"], ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":"))
            snapshot["digest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return {"ok": True, "path": str(p), "count": snapshot["count"],
                "digest": snapshot["digest"], "schema": SCHEMA_VERSION}

    def import_snapshot(self, path: str | Path, *, merge: bool = True) -> dict:
        """导入快照：校验 digest 与逐条 checksum；默认 merge（不覆盖已有 id）。"""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("kind") != "amika_permanent_memory_snapshot":
            raise ValueError("not a permanent memory snapshot")
        if int(data.get("schema", 0)) != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema: {data.get('schema')}")
        records = data.get("records") or []
        canonical = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if data.get("digest") != digest:
            raise ValueError("snapshot digest mismatch")
        bad = []
        for rec in records:
            if _checksum(rec) != rec.get("checksum"):
                bad.append(rec.get("id"))
        if bad:
            raise ValueError(f"record checksum mismatch: {bad[:5]}")
        inserted = 0
        skipped = 0
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = {r["id"] for r in self._conn.execute("SELECT id FROM memories").fetchall()}
                for rec in records:
                    if rec["id"] in existing:
                        if merge:
                            skipped += 1
                            continue
                        self._conn.execute("DELETE FROM memories WHERE id=?", (rec["id"],))
                    self._insert(dict(rec))
                    inserted += 1
                if data.get("model_version"):
                    self._meta_set("model_version", str(data["model_version"]))
                self._meta_set("last_import_at", str(_now(None)))
                self._event("import_snapshot", None, None,
                            {"path": str(path), "inserted": inserted, "skipped": skipped},
                            _now(None))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return {"ok": True, "inserted": inserted, "skipped": skipped,
                "total_in_snapshot": len(records), "model_version": self.model_version()}

    def stats(self) -> dict:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) c FROM memories").fetchone()["c"]
            by_layer = {r["layer"]: r["c"] for r in self._conn.execute(
                "SELECT layer, COUNT(*) c FROM memories WHERE status=? GROUP BY layer",
                (ACTIVE,)).fetchall()}
            by_status = {r["status"]: r["c"] for r in self._conn.execute(
                "SELECT status, COUNT(*) c FROM memories GROUP BY status").fetchall()}
            events = self._conn.execute("SELECT COUNT(*) c FROM memory_events").fetchone()["c"]
            return {"path": str(self.path), "total_records": int(total),
                    "active_by_layer": by_layer, "by_status": by_status,
                    "events": int(events), "model_version": self._meta_get("model_version", ""),
                    "schema": SCHEMA_VERSION}


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="青龙永久记忆库 CLI")
    ap.add_argument("--db", default="data/permanent_memory/memory.sqlite3")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_add = sub.add_parser("add")
    p_add.add_argument("content")
    p_add.add_argument("--layer", default="semantic", choices=list(LAYERS))
    p_add.add_argument("--key", default=None)
    p_add.add_argument("--source", default="")
    p_add.add_argument("--importance", type=float, default=0.6)
    p_add.add_argument("--confidence", type=float, default=0.7)
    p_rec = sub.add_parser("recall")
    p_rec.add_argument("query")
    p_rec.add_argument("-k", type=int, default=8)
    p_rec.add_argument("--layer", action="append", default=None)
    p_ctx = sub.add_parser("context")
    p_ctx.add_argument("query")
    p_ctx.add_argument("--max-chars", type=int, default=1800)
    p_sub = sub.add_parser("consolidate")
    p_sub.add_argument("--min-access", type=int, default=2)
    p_exp = sub.add_parser("export")
    p_exp.add_argument("path")
    p_imp = sub.add_parser("import")
    p_imp.add_argument("path")
    p_imp.add_argument("--replace", action="store_true")
    p_mv = sub.add_parser("set-model")
    p_mv.add_argument("version")
    sub.add_parser("stats")
    sub.add_parser("check")
    p_f = sub.add_parser("forget")
    p_f.add_argument("identifier")
    p_f.add_argument("--hard", action="store_true")
    p_h = sub.add_parser("history")
    p_h.add_argument("key")
    args = ap.parse_args(argv)
    with PermanentMemory(args.db) as mem:
        if args.cmd == "add":
            out = mem.remember(args.content, layer=args.layer, key=args.key,
                               source=args.source, importance=args.importance,
                               confidence=args.confidence)
            out = {"action": out["action"], "id": out["id"],
                   "superseded_ids": out["superseded_ids"]}
        elif args.cmd == "recall":
            out = mem.recall(args.query, k=args.k, layers=args.layer)
        elif args.cmd == "context":
            out = {"context": mem.build_context(args.query, max_chars=args.max_chars)}
        elif args.cmd == "consolidate":
            out = mem.consolidate(min_access=args.min_access)
        elif args.cmd == "export":
            out = mem.export_snapshot(args.path)
        elif args.cmd == "import":
            out = mem.import_snapshot(args.path, merge=not args.replace)
        elif args.cmd == "set-model":
            mem.set_model_version(args.version)
            out = {"model_version": mem.model_version()}
        elif args.cmd == "check":
            out = mem.check_integrity()
        elif args.cmd == "forget":
            out = {"ok": mem.forget(args.identifier, hard=args.hard)}
        elif args.cmd == "history":
            out = mem.history(args.key)
        else:
            out = mem.stats()
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
