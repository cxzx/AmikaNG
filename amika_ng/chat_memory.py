"""网关侧长期记忆（跨会话）：对话自动落库 + 每轮按相关度召回注入。

设计要点
  * 存储复用自研 ``selfmodel/memory_store.py``（SQLite + FTS5 + NumPy 哈希向量），
    不依赖任何外部服务或网络，数据全部落在 ``memory.db_path`` 指向的本机库。
  * 写入两类：``kind="turn"``（整轮对话）、``kind="fact"``（用户自述事实/偏好，正则挑出）。
  * 读取：拿最近一条用户消息做混合检索（FTS 字面 + 向量余弦），过滤低分与近重复，
    压成一段 system 提示词插到 messages 里，模型不需要任何工具调用就能"记得"。
  * 关掉：``memory.enabled=false`` 或 ``memory.chat.enabled=false``。

注意：这里的"记忆"是可审计的本地数据，用户可以随时通过 ``/v1/memory`` 查看、新增、
搜索与删除，不做任何隐藏写入。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("amika_ng.chat_memory")

_WS = re.compile(r"\s+")
_SENT_SPLIT = re.compile(r"[。！？!?;\n]+")
_PUNCT = re.compile(r"[^\w\u4e00-\u9fff\u3040-\u30ff\u0400-\u04ff]+")


def _tokens(text: str) -> set[str]:
    """轻量词元：CJK / 西里尔做字符 2-gram，拉丁做整词。用于字面覆盖度打分。"""
    low = _PUNCT.sub(" ", str(text or "").lower())
    out: set[str] = set()
    for chunk in low.split():
        if re.fullmatch(r"[a-z0-9_]+", chunk):
            if len(chunk) >= 2:
                out.add(chunk)
            continue
        for i in range(len(chunk) - 1):
            out.add(chunk[i:i + 2])
        if len(chunk) == 1:
            out.add(chunk)
    return out


def _coverage(query_tokens: set[str], content_tokens: set[str]) -> float:
    """查询词元里有几成出现在内容中（0~1）。"""
    if not query_tokens:
        return 0.0
    return len(query_tokens & content_tokens) / len(query_tokens)

# 用户自述类事实：命中就额外存一条 kind="fact" 的短记忆，召回时比整轮对话更精准
_FACT_RE = re.compile(
    r"(我叫|我是|我的名字|我在|我住|我家|我的电话|我的邮箱|我的账号|我的设备|我在做|我在学|我在开发|"
    r"我喜欢|我不喜欢|我讨厌|我要|我想要|我打算|我需要|我负责|我的偏好|记住|别忘了|以后都|从现在起|"
    r"мечта|зовут|живу|работаю)"
)

_STORE_MODULE = None
_STORE_LOCK = threading.Lock()
_INSTANCES: dict[str, "ChatMemory"] = {}


def _load_store_module():
    """按文件直接加载 memory_store，绕开 selfmodel 包的重量级 __init__ 依赖。"""
    global _STORE_MODULE
    if _STORE_MODULE is not None:
        return _STORE_MODULE
    with _STORE_LOCK:
        if _STORE_MODULE is not None:
            return _STORE_MODULE
        path = Path(__file__).resolve().parent / "selfmodel" / "memory_store.py"
        spec = importlib.util.spec_from_file_location("amika_ng_memory_store", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"无法加载记忆存储模块: {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _STORE_MODULE = module
        return module


def _clean(text: Any) -> str:
    return _WS.sub(" ", str(text or "")).strip()


def _msg_text(message: Any) -> str:
    """把 OpenAI 风格 message 的 content 折叠成纯文本（兼容多段 content）。"""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for piece in content:
            if isinstance(piece, dict):
                parts.append(str(piece.get("text") or piece.get("content") or ""))
            elif isinstance(piece, str):
                parts.append(piece)
        return " ".join(parts)
    return ""


def _looks_broken(text: str) -> bool:
    """明显是坏的回复（替换符、单字符刷屏、极短碎片）不写进记忆，避免污染后续召回。"""
    text = _clean(text)
    if len(text) < 4:
        return True
    if "\ufffd" in text:
        return True
    compressed = re.sub(r"\s+", "", text)
    if not compressed:
        return True
    most = max(compressed.count(ch) for ch in set(compressed))
    return most / len(compressed) > 0.45


def last_user_text(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            return _clean(_msg_text(message))
    return ""


class ChatMemory:
    """单个记忆库的读写门面；同一 db_path 只建一个实例。"""

    def __init__(self, cfg: dict, base_dir: Path):
        self.cfg = cfg or {}
        chat = self.cfg.get("chat")
        self.chat_cfg: dict = chat if isinstance(chat, dict) else {}
        self.enabled = bool(self.cfg.get("enabled", True)) and bool(self.chat_cfg.get("enabled", True))
        self.top_k = max(1, int(self.chat_cfg.get("top_k") or 5))
        self.max_chars = max(200, int(self.chat_cfg.get("max_chars") or 900))
        self.write_turns = bool(self.chat_cfg.get("write_turns", True))
        self.min_user_chars = max(1, int(self.chat_cfg.get("min_user_chars") or 4))
        self.min_score = float(self.chat_cfg.get("min_score") or 0.22)
        self.max_content_chars = max(200, int(self.chat_cfg.get("max_content_chars") or 800))
        raw_mode = str(self.chat_cfg.get("recall_mode") or "proactive").strip().lower()
        if raw_mode not in ("proactive", "reactive"):
            log.warning("recall_mode=%r 非法，回退 proactive", raw_mode)
            raw_mode = "proactive"
        self.recall_mode = raw_mode
        # T407 时间时效衰减（默认关闭）：启用后老记忆按半衰期降权，近期记忆优先。
        decay_cfg = self.chat_cfg.get("time_decay") if isinstance(self.chat_cfg.get("time_decay"), dict) else {}
        self.decay_enabled = bool(decay_cfg.get("enabled", False))
        try:
            self.decay_half_life_days = max(0.01, float(decay_cfg.get("half_life_days") or 30.0))
        except (TypeError, ValueError):
            self.decay_half_life_days = 30.0
        try:
            self.decay_weight = min(1.0, max(0.0, float(decay_cfg.get("weight") or 0.3)))
        except (TypeError, ValueError):
            self.decay_weight = 0.3
        # T727 使用反馈重排（rerank-by-usage）：首轮只做了时间衰减，没有「被真正用到」的信号。
        # 这里按记忆条目被召回/被引用的次数给一个饱和加成，冷启动阶段一律 0 加成。
        uf_cfg = self.chat_cfg.get("usage_feedback") if isinstance(self.chat_cfg.get("usage_feedback"), dict) else {}
        self.uf_enabled = bool(uf_cfg.get("enabled", True))
        try:
            self.uf_weight = min(0.5, max(0.0, float(uf_cfg.get("weight") or 0.15)))
        except (TypeError, ValueError):
            self.uf_weight = 0.15
        try:
            self.uf_saturate = max(1.0, float(uf_cfg.get("saturate_at") or 5.0))
        except (TypeError, ValueError):
            self.uf_saturate = 5.0
        self._uf_path: Optional[Path] = None
        if self.uf_enabled:
            raw_uf = str(uf_cfg.get("path") or "data/mem_usage.json")
            try:
                p = Path(raw_uf).expanduser()
                self._uf_path = p if p.is_absolute() else (Path(base_dir) / p).resolve()
            except Exception:  # noqa: BLE001
                self._uf_path = None
        self._uf: dict[str, int] = {}
        self._uf_dirty = 0
        self._uf_last_save = 0.0
        self._load_usage()
        self.recall_stats = {
            "auto_calls": 0, "auto_hits": 0, "auto_chars": 0,
            "explicit_calls": 0, "explicit_hits": 0, "explicit_chars": 0,
            "usage_boosts": 0,
        }
        embedding = self.cfg.get("embedding") if isinstance(self.cfg.get("embedding"), dict) else {}
        self.dim = max(8, int(embedding.get("dim") or 256))
        raw_db = str(self.cfg.get("db_path") or "data/amika_ng.db")
        db_path = Path(raw_db).expanduser()
        self.db_path = db_path if db_path.is_absolute() else (Path(base_dir) / db_path).resolve()
        self._store = None
        self._lock = threading.RLock()
        self._recent: dict[str, float] = {}

    # ------------------------------------------------------------------ 存储
    def store(self):
        if self._store is None:
            with self._lock:
                if self._store is None:
                    module = _load_store_module()
                    self.db_path.parent.mkdir(parents=True, exist_ok=True)
                    self._store = module.MemoryStore(self.db_path, module.HashingEmbedder(self.dim))
        return self._store

    # ------------------------------------------------------------------ 读
    def search(self, query: str, k: Optional[int] = None) -> list[dict]:
        query = _clean(query)
        if not query:
            return []
        try:
            return self.store().search(query, k=int(k or self.top_k * 2))
        except Exception as exc:
            log.warning("记忆检索失败: %s", exc)
            return []

    # ------------------------------------------------- 使用反馈（rerank-by-usage）
    def _usage_key(self, hit: Optional[dict] = None, mem_id: Any = None) -> str:
        """命中键：优先用库内 id，保证「同一条记忆被反复用到」能累计。"""
        raw = mem_id if mem_id is not None else (hit or {}).get("id")
        if raw is not None and str(raw).strip():
            return f"id:{str(raw).strip()}"
        content = _clean((hit or {}).get("content"))
        return f"h:{abs(hash(content)):x}" if content else ""

    def _load_usage(self) -> None:
        if not self._uf_path or not self._uf_path.exists():
            return
        try:
            raw = json.loads(self._uf_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                counts = raw.get("counts") if isinstance(raw.get("counts"), dict) else raw
                self._uf = {str(k): int(v) for k, v in counts.items() if str(k) and isinstance(v, (int, float))}
        except Exception as exc:  # noqa: BLE001
            log.warning("读取记忆使用计数失败（忽略，从零开始）: %s", exc)
            self._uf = {}

    def _save_usage(self, force: bool = False) -> None:
        if not self._uf_path or not self._uf_dirty:
            return
        now = time.time()
        if not force and now - self._uf_last_save < 30.0:
            return
        with self._lock:
            try:
                self._uf_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._uf_path.with_suffix(self._uf_path.suffix + ".tmp")
                tmp.write_text(json.dumps({"version": 1, "counts": self._uf},
                                          ensure_ascii=False), encoding="utf-8")
                tmp.replace(self._uf_path)
                self._uf_dirty = 0
                self._uf_last_save = now
            except Exception as exc:  # noqa: BLE001
                log.warning("写入记忆使用计数失败: %s", exc)

    def usage_boost(self, hit: Optional[dict] = None, mem_id: Any = None) -> float:
        """饱和加成：用到 1 次≈0.5·w，用到 saturate 次≈w，之后不再涨（防止热门条目垄断）。"""
        if not self.uf_enabled or self.uf_weight <= 0:
            return 0.0
        key = self._usage_key(hit, mem_id)
        if not key:
            return 0.0
        n = self._uf.get(key, 0)
        if n <= 0:
            return 0.0
        ratio = math.log1p(n) / math.log1p(max(1.0, self.uf_saturate))
        return self.uf_weight * min(1.0, ratio)

    def mark_used(self, hit: Optional[dict] = None, mem_id: Any = None,
                  *, times: int = 1, flush: bool = False) -> int:
        """记一次「真被用到」。调用方在记忆内容进入回复/被工具采用时调用。"""
        if not self.uf_enabled:
            return 0
        key = self._usage_key(hit, mem_id)
        if not key:
            return 0
        with self._lock:
            self._uf[key] = int(self._uf.get(key, 0)) + max(1, int(times))
            new = self._uf[key]
            self._uf_dirty += 1
        self._save_usage(force=flush)
        return new

    def usage_snapshot(self) -> dict:
        return {"enabled": self.uf_enabled, "weight": self.uf_weight,
                "saturate_at": self.uf_saturate, "counts": dict(self._uf),
                "path": str(self._uf_path or "")}

    def _score(self, query_tokens: set[str], hit: dict) -> float:
        """字面覆盖度 + 向量相似度混合打分（向量分数绝对值偏小，做归一化后只占三成）。"""
        content = f"{hit.get('title') or ''}\n{hit.get('content') or ''}"
        cover = _coverage(query_tokens, _tokens(content))
        vec = float(hit.get("vector_score") or 0.0)
        semantic = 0.65 * cover + 0.35 * min(1.0, vec / 0.12)
        if self.decay_enabled:
            recency = self._time_factor(hit.get("created_at"))
            base = (1.0 - self.decay_weight) * semantic + self.decay_weight * recency
        else:
            base = semantic
        # 使用反馈只在「本来就有相关性」时加成，避免高频但与问题无关的记忆被顶上来。
        boost = self.usage_boost(hit)
        if boost > 0 and (cover > 0 or vec > 0):
            base = min(1.0, base + boost)
            self.recall_stats["usage_boosts"] = int(self.recall_stats.get("usage_boosts", 0)) + 1
        return base

    def _time_factor(self, created_at: Any) -> float:
        """把 created_at 折成 0~1 的近度分：0.5 ** (年龄/半衰期)。解析失败返回 1（不惩罚）。"""
        ts = self._parse_ts(created_at)
        if ts is None:
            return 1.0
        age_days = max(0.0, (time.time() - ts) / 86400.0)
        return 0.5 ** (age_days / self.decay_half_life_days)

    def _parse_ts(self, created_at: Any) -> Optional[float]:
        """兼容 epoch 数字与 ISO 字符串（'2026-12-20' / '2026-12-20 10:00:00'）。"""
        if created_at is None:
            return None
        if isinstance(created_at, (int, float)):
            return float(created_at)
        text = str(created_at).strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                import datetime as _dt
                return _dt.datetime.strptime(text[:len(fmt) + 2 if fmt.endswith("%S") else 10], fmt).timestamp()
            except ValueError:
                continue
        return None

    def rank(self, query: str, hits: list[dict]) -> list[dict]:
        """对已检出的候选做打分重排（含时间衰减与使用反馈），供检索层与评测脚本复用。"""
        return self._pick(query, list(hits or []))

    def _pick(self, query: str, hits: list[dict]) -> list[dict]:
        query_tokens = _tokens(query)
        scored: list[dict] = []
        for hit in hits:
            score = self._score(query_tokens, hit)
            if score < self.min_score:
                continue
            item = dict(hit)
            item["match"] = round(score, 4)
            scored.append(item)
        scored.sort(key=lambda h: h["match"], reverse=True)
        picked: list[dict] = []
        seen: set[str] = set()
        for item in scored:
            key = _clean(item.get("content"))[:60]
            if not key or key in seen:
                continue
            seen.add(key)
            picked.append(item)
            if len(picked) >= self.top_k:
                break
        return picked

    def recall_block(self, query: str, scope: Optional[str] = None, *, explicit: bool = False) -> str:
        """recall_mode=proactive 时自动召回；reactive 时只有显式调用才召回。

        思想来源（只登记思想，未复制源码）：Kaggle 5 Days of AI · Day 3b Agent Memory，
        reactive（按需检索，省 token）与 proactive（每轮预载，召回有保证但更贵）是取舍。
        默认 proactive，保持既有线上行为不变。
        """
        if not self.enabled:
            return ""
        if self.recall_mode == "reactive" and not explicit:
            return ""
        block = self._recall_block(query, scope)
        bucket = "explicit" if explicit else "auto"
        with self._lock:
            self.recall_stats[f"{bucket}_calls"] += 1
            if block:
                self.recall_stats[f"{bucket}_hits"] += 1
                self.recall_stats[f"{bucket}_chars"] += len(block)
        return block

    def recall_on_demand(self, query: str, scope: Optional[str] = None) -> str:
        """显式检索入口：reactive 模式下用它按需取记忆。"""
        return self.recall_block(query, scope=scope, explicit=True)

    def _recall_block(self, query: str, scope: Optional[str] = None) -> str:
        """把相关记忆压成一段可直接塞进 messages 的 system 文本；没有命中返回空串。

        ``scope`` 非空时只召回 ``source == scope`` 的条目——记忆按项目隔离，
        别的项目/别的对话不会读到这里的记忆。
        """
        query = _clean(query)
        if len(query) < self.min_user_chars:
            return ""
        hits = self._pick(query, self.search(query, k=max(8, self.top_k * 5)))
        if scope:
            hits = [h for h in hits if str(h.get("source") or "") == scope]
        if not hits:
            return ""
        lines = []
        used = 0
        for hit in hits:
            content = _clean(hit.get("content"))
            if not content:
                continue
            if len(content) > 220:
                content = content[:220] + "…"
            day = str(hit.get("created_at") or "")[:10]
            kind = str(hit.get("kind") or "note")
            tag = {"fact": "事实", "turn": "对话", "pref": "偏好"}.get(kind, kind)
            line = f"- [{day}·{tag}] {content}"
            if used + len(line) > self.max_chars:
                break
            lines.append(line)
            used += len(line)
        if not lines:
            return ""
        # 进入召回块＝被真正看到，记一次使用计数（异步落盘，30s 节流）
        for hit in hits:
            if f"- [{str(hit.get('created_at') or '')[:10]}·" in "\n".join(lines):
                self.mark_used(hit)
        return (
            "【长期记忆·本地库自动召回】\n"
            "以下是与你当前这句话相关的历史片段，仅供参考：与当前问题无关就忽略；"
            "不要逐条复述，也不要说\"根据记忆\"，像本来就知道一样自然地用。\n"
            + "\n".join(lines)
        )

    # ------------------------------------------------------------------ 写
    def _exists(self, content: str, source: str = "") -> bool:
        sql = "SELECT id FROM memories WHERE content=?"
        params: list[Any] = [content]
        if source:
            sql += " AND source=?"
            params.append(source)
        with self.store()._lock:  # noqa: SLF001 - 自有模块，直接复用连接
            row = self.store()._conn.execute(sql + " LIMIT 1", params).fetchone()
        return row is not None

    def add(self, content: str, *, title: str = "", kind: str = "note",
            source: str = "api", tags: Any = None) -> int:
        content = _clean(content)
        if not content:
            raise ValueError("记忆内容不能为空")
        return int(self.store().add_memory(content, title=title, kind=kind,
                                            source=source, tags=tags))

    def _facts(self, user_text: str) -> list[str]:
        out = []
        for sentence in _SENT_SPLIT.split(user_text):
            sentence = _clean(sentence)
            if not sentence or len(sentence) > 200:
                continue
            if _FACT_RE.search(sentence):
                out.append(sentence)
        return out[:3]

    def remember_turn(self, user_text: str, assistant_text: str, *,
                      channel: str = "", model: str = "", scope: str = "") -> int:
        """落一轮对话；返回新记忆 id，跳过时返回 0。scope 落进 source 字段做项目隔离。"""
        if not self.enabled or not self.write_turns:
            return 0
        user_text = _clean(user_text)
        if len(user_text) < self.min_user_chars:
            return 0
        assistant_text = _clean(assistant_text)
        if _looks_broken(assistant_text):
            log.info("回复质量不达标，跳过记忆写入")
            return 0
        source = scope or channel or "gateway"
        content = _clean(
            f"用户：{user_text[:self.max_content_chars]} Amika：{assistant_text[:self.max_content_chars]}"
        )
        title = user_text[:32]
        new_id = 0
        try:
            if not self._exists(content, source):
                new_id = self.add(content, title=title, kind="turn",
                                  source=source,
                                  tags=[t for t in (model,) if t])
            for fact in self._facts(user_text):
                fact_content = f"用户自述：{fact}"
                if not self._exists(fact_content, source):
                    self.add(fact_content, title=fact[:32], kind="fact", source=source)
        except Exception as exc:
            log.warning("记忆写入失败: %s", exc)
        return new_id

    # ------------------------------------------------------------------ 管理
    def list(self, *, kind: Optional[str] = None, limit: int = 50) -> list[dict]:
        try:
            return self.store().list_memories(kind=kind, limit=int(limit))
        except Exception as exc:
            log.warning("记忆列举失败: %s", exc)
            return []

    def forget(self, mem_id: int) -> bool:
        try:
            return bool(self.store().delete_memory(int(mem_id)))
        except Exception as exc:
            log.warning("记忆删除失败: %s", exc)
            return False

    def stats(self) -> dict:
        try:
            with self.store()._lock:  # noqa: SLF001
                rows = self.store()._conn.execute(
                    "SELECT kind, COUNT(*) AS n FROM memories WHERE archived=0 GROUP BY kind"
                ).fetchall()
            return {
                "enabled": self.enabled,
                "db_path": str(self.db_path),
                "dim": self.dim,
                "top_k": self.top_k,
                "recall_mode": self.recall_mode,
                "recall_stats": dict(self.recall_stats),
                "counts": {row["kind"]: int(row["n"]) for row in rows},
                "total": sum(int(row["n"]) for row in rows),
            }
        except Exception as exc:
            return {"enabled": self.enabled, "db_path": str(self.db_path), "error": str(exc)}


def get_chat_memory(cfg: dict, base_dir: str | Path) -> Optional[ChatMemory]:
    """按配置取（并缓存）记忆实例；配置关闭时返回 None。"""
    if not isinstance(cfg, dict) or not cfg.get("enabled", True):
        return None
    base = Path(base_dir)
    raw_db = str(cfg.get("db_path") or "data/amika_ng.db")
    db_path = Path(raw_db).expanduser()
    if not db_path.is_absolute():
        db_path = (base / db_path).resolve()
    key = f"{db_path}|{cfg.get('embedding')}"
    with _STORE_LOCK:
        inst = _INSTANCES.get(key)
        if inst is None:
            inst = ChatMemory(cfg, base)
            _INSTANCES[key] = inst
        return inst if inst.enabled else None