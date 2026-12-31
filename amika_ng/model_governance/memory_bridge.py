# -*- coding: utf-8 -*-
"""永久记忆与网关/对话记忆的桥接层（主库自包含，不依赖私有 AmikaAssistant）。"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .permanent_memory import PermanentMemory

_KIND_TO_LAYER = {
    "identity": "identity", "identity_name": "identity",
    "preference": "preference", "pref": "preference",
    "fact": "semantic", "semantic": "semantic", "knowledge": "semantic",
    "procedure": "procedural", "procedural": "procedural", "skill": "procedural",
    "note": "episodic", "episodic": "episodic", "event": "episodic",
}
_LAYER_TO_KIND = {"semantic": "fact", "preference": "fact", "procedural": "procedure",
                  "episodic": "note", "identity": "fact"}


def last_user_text(messages: list[dict] | None) -> str:
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        if str(m.get("role") or "") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            parts = []
            for p in c:
                if isinstance(p, dict) and p.get("type") == "text":
                    parts.append(str(p.get("text") or ""))
                elif isinstance(p, str):
                    parts.append(p)
            return "\n".join(parts)
    return ""


class PermanentChatMemory:
    """PermanentMemory 的 ChatMemory 兼容适配器。"""

    def __init__(self, cfg: dict | None = None, base_dir: str | Path | None = None):
        self.cfg = dict(cfg or {})
        self.base_dir = Path(base_dir) if base_dir else Path(".")
        self.chat_cfg = self.cfg.get("chat") if isinstance(self.cfg.get("chat"), dict) else {}
        self.enabled = bool(self.cfg.get("enabled", True)) and bool(self.chat_cfg.get("enabled", True))
        self.recall_mode = str(self.chat_cfg.get("recall_mode") or "proactive").strip().lower()
        if self.recall_mode not in ("proactive", "reactive"):
            self.recall_mode = "proactive"
        td = self.chat_cfg.get("time_decay") if isinstance(self.chat_cfg.get("time_decay"), dict) else {}
        self.decay_enabled = bool(td.get("enabled", False))
        self.decay_half_life_days = float(td.get("half_life_days", 7.0) or 7.0)
        self.decay_weight = float(td.get("weight", 0.4) if td.get("weight") is not None else 0.4)
        uf = self.chat_cfg.get("usage_feedback") if isinstance(self.chat_cfg.get("usage_feedback"), dict) else {}
        self.usage_enabled = bool(uf.get("enabled", False))
        self.usage_weight = float(uf.get("weight", 0.15) if uf.get("weight") is not None else 0.15)
        raw_usage_path = uf.get("path") or self.chat_cfg.get("usage_path")
        if raw_usage_path:
            up = Path(str(raw_usage_path))
            self.usage_path = up if up.is_absolute() else (self.base_dir / up)
        else:
            self.usage_path = None
        self._usage_counts: dict[str, int] | None = None
        self.recall_stats = {"auto_calls": 0, "auto_hits": 0, "explicit_calls": 0,
                             "explicit_hits": 0, "usage_boosts": 0}
        self._mem: PermanentMemory | None = None
        self._db_path: Path | None = None

    def _resolve_db_path(self) -> Path:
        raw = self.cfg.get("permanent_db_path") or self.cfg.get("db_path")
        if not raw:
            raw = "data/permanent_memory/chat_memory.sqlite3"
        p = Path(str(raw))
        if not p.is_absolute():
            p = self.base_dir / p
        return p

    def _ensure(self) -> PermanentMemory:
        if self._mem is None:
            self._db_path = self._resolve_db_path()
            self._mem = PermanentMemory(self._db_path)
        return self._mem

    def store(self):
        return self

    def close(self):
        if self._mem is not None:
            self._mem.close()
            self._mem = None

    @staticmethod
    def _tokens(text: str) -> set[str]:
        s = str(text or "").lower()
        out = set(re.findall(r"[a-z0-9_]+", s))
        for seg in re.findall(r"[\u3400-\u9fff]+", s):
            if len(seg) == 1:
                out.add(seg)
            else:
                out.update(seg[i:i + 2] for i in range(len(seg) - 1))
        return out

    def _parse_ts(self, value) -> float | None:
        if value is None or value == "":
            return None
        if isinstance(value, (int, float)):
            return float(value)
        s = str(value).strip()
        if not s:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d",
                    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
            try:
                dt = datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except Exception:
                continue
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except Exception:
            return None

    def _time_factor(self, created_at) -> float:
        if not self.decay_enabled:
            return 1.0
        ts = self._parse_ts(created_at)
        if ts is None:
            return 1.0
        age_days = max(0.0, (time.time() - ts) / 86400.0)
        hl = max(0.01, self.decay_half_life_days)
        return float(math.pow(0.5, age_days / hl))

    def _score(self, q_tokens, hit: dict) -> float:
        q = set(q_tokens or [])
        content = str(hit.get("content") or "") + " " + str(hit.get("title") or "")
        h = self._tokens(content)
        coverage = (len(q & h) / len(q)) if q else 0.0
        base = coverage
        if self.decay_enabled:
            w = max(0.0, min(1.0, self.decay_weight))
            return (1.0 - w) * base + w * self._time_factor(hit.get("created_at"))
        return base

    def _to_item(self, d: dict) -> dict:
        meta = d.get("metadata") or {}
        created = datetime.fromtimestamp(float(d.get("created_at") or 0), timezone.utc).isoformat(timespec="seconds")
        return {
            "id": d["id"], "title": meta.get("title") or str(d.get("content", ""))[:32],
            "content": d.get("content", ""),
            "kind": meta.get("kind") or _LAYER_TO_KIND.get(d.get("layer"), "note"),
            "layer": d.get("layer"), "source": d.get("source", ""),
            "tags": meta.get("tags") or [], "created_at": created,
            "updated_at": d.get("updated_at"), "score": float(d.get("score") or 0.0),
            "vector_score": float(d.get("score") or 0.0),
            "importance": d.get("importance"), "confidence": d.get("confidence"),
            "scope": meta.get("scope", "default"),
        }

    def search(self, q: str, k: int = 5, scope: str | None = None) -> list[dict]:
        mem = self._ensure()
        hits = mem.recall(str(q or ""), k=max(1, int(k)) * 4 if scope is not None else max(1, int(k)),
                          update_access=False)
        items = [self._to_item(h) for h in hits]
        if scope is not None:
            items = [x for x in items if x["scope"] == str(scope)]
        return items[:max(1, int(k))]

    def list(self, kind: str | None = None, limit: int = 100, scope: str | None = None,
             status: str = "active") -> list[dict]:
        mem = self._ensure()
        layer = _KIND_TO_LAYER.get(str(kind)) if kind else None
        rows = mem.list(layer=layer, status=status, limit=100000)
        items = [self._to_item(r) for r in rows]
        if scope is not None:
            items = [x for x in items if x["scope"] == str(scope)]
        return items[:max(1, int(limit))]

    def _build_block(self, hits: list[dict], max_chars: int) -> str:
        if not hits:
            return ""
        header = "【永久记忆】以下为跨会话保留的长期记忆，仅作事实参考；与用户当前表述或证据冲突时以当前为准。\n"
        out = [header]
        used = len(header)
        for h in hits:
            line = f"- [{h['layer']}] {h['content']}\n"
            if used + len(line) > max_chars:
                if len(out) == 1 and max_chars - used > 12:
                    out.append(line[: max_chars - used - 2].rstrip() + "…\n")
                break
            out.append(line)
            used += len(line)
        return "".join(out)

    def recall_block(self, query: str, scope: str | None = None) -> str:
        if not self.enabled:
            return ""
        q = str(query or "").strip()
        min_chars = int(self.chat_cfg.get("min_user_chars", 4) or 0)
        if len(q) < min_chars:
            return ""
        if self.recall_mode == "reactive":
            return ""
        self.recall_stats["auto_calls"] += 1
        hits = self.search(q, k=int(self.chat_cfg.get("top_k", 5) or 5), scope=scope)
        min_score = float(self.chat_cfg.get("min_score", 0.0) or 0.0)
        hits = [h for h in hits if h["score"] >= min_score]
        block = self._build_block(hits, int(self.chat_cfg.get("max_chars", 900) or 900))
        if block:
            self.recall_stats["auto_hits"] += 1
        return block

    def recall_on_demand(self, query: str, scope: str | None = None) -> str:
        if not self.enabled:
            return ""
        self.recall_stats["explicit_calls"] += 1
        hits = self.search(str(query or ""), k=int(self.chat_cfg.get("top_k", 5) or 5), scope=scope)
        block = self._build_block(hits, int(self.chat_cfg.get("max_chars", 900) or 900))
        if block:
            self.recall_stats["explicit_hits"] += 1
        return block

    def add(self, content: str, title: str = "", kind: str = "note", source: str = "",
            tags: list | None = None, scope: str | None = None, layer: str | None = None,
            key: str | None = None, importance: float = 0.6,
            confidence: float = 0.7) -> str:
        content = str(content or "").strip()
        if not content:
            raise ValueError("content is required")
        if scope is None:
            scope = source if source and source not in ("api", "chat", "chat_memory") else "amika"
        ly = layer or _KIND_TO_LAYER.get(str(kind or "note"), "episodic")
        meta = {"title": str(title or content[:32]), "kind": str(kind or "note"),
                "tags": list(tags or []), "scope": str(scope)}
        out = self._ensure().remember(
            content, layer=ly, key=key, source=str(source or "chat_memory"),
            importance=float(importance), confidence=float(confidence), metadata=meta,
        )
        return out["id"]

    def remember_turn(self, user_text: str, assistant_text: str = "", *, channel: str = "",
                      model: str = "", scope: str = "default") -> str | None:
        if not self.enabled or not self.chat_cfg.get("write_turns", True):
            return None
        text = str(user_text or "").strip()
        min_chars = int(self.chat_cfg.get("min_user_chars", 4) or 0)
        if len(text) < min_chars:
            return None
        max_chars = int(self.chat_cfg.get("max_content_chars", 800) or 800)
        text = text[:max_chars]
        pref_markers = ("记住", "以后都", "以后请", "我喜欢", "我不喜欢", "我偏好",
                        "不要", "务必", "remember", "always", "prefer")
        if any(m in text or m in text.lower() for m in pref_markers):
            layer, kind, importance = "preference", "fact", 0.75
        else:
            layer, kind, importance = "episodic", "note", 0.4
        meta = {"scope": str(scope or "default"), "channel": str(channel or ""),
                "model": str(model or ""), "kind": kind, "role": "user", "title": text[:32]}
        out = self._ensure().remember(
            text, layer=layer, key=None, source=f"chat:{channel or 'unknown'}",
            importance=importance, confidence=0.65, metadata=meta,
        )
        return out["id"]

    def forget(self, identifier: Any) -> bool:
        return self._ensure().forget(str(identifier), hard=False)

    def _load_usage(self) -> dict[str, int]:
        if self._usage_counts is not None:
            return self._usage_counts
        counts: dict[str, int] = {}
        if self.usage_path and self.usage_path.exists():
            try:
                data = json.loads(self.usage_path.read_text(encoding="utf-8"))
                counts = {str(k): int(v) for k, v in (data.get("counts") or {}).items()}
            except Exception:
                counts = {}
        self._usage_counts = counts
        return counts

    def _save_usage(self):
        if not self.usage_path:
            return
        try:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.usage_path.with_name(self.usage_path.name + f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"counts": self._load_usage()}, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.usage_path)
        except Exception:
            pass

    def mark_used(self, mem_id: Any, flush: bool = False):
        counts = self._load_usage()
        k = str(mem_id)
        counts[k] = int(counts.get(k, 0)) + 1
        if flush:
            self._save_usage()

    def usage_snapshot(self) -> dict:
        return {"counts": dict(self._load_usage())}

    def usage_boost(self, mem_id: Any = None) -> float:
        if not self.usage_enabled or self.usage_weight <= 0 or mem_id is None:
            return 0.0
        c = int(self._load_usage().get(str(mem_id), 0))
        if c <= 0:
            return 0.0
        return round(self.usage_weight * min(1.0, c / 5.0), 8)

    def rank(self, query: str, hits: list[dict]) -> list[dict]:
        q_tokens = self._tokens(query)
        ranked = []
        boosted = False
        for h in hits:
            base = self._score(q_tokens, h)
            b = self.usage_boost(h.get("id"))
            if b > 0:
                boosted = True
            item = dict(h)
            item["score"] = round(base + b, 6)
            ranked.append(item)
        if boosted:
            self.recall_stats["usage_boosts"] += 1
        ranked.sort(key=lambda x: x.get("score", 0.0), reverse=True)
        return ranked

    def stats(self) -> dict:
        base = self._ensure().stats()
        base.update({"enabled": self.enabled, "recall_mode": self.recall_mode,
                     "recall_stats": dict(self.recall_stats),
                     "decay_enabled": self.decay_enabled,
                     "usage_enabled": self.usage_enabled})
        return base


def get_chat_memory(cfg: dict | None = None, base_dir: str | Path | None = None) -> PermanentChatMemory:
    return PermanentChatMemory(cfg, base_dir)
