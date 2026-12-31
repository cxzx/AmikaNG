"""会话上下文压缩与状态隔离（clean-room 自研，纯标准库）。

思想来源（只借鉴公开概念，不复制第三方源码或数据）：
  https://www.kaggle.com/code/kaggle5daysofai/day-3a-agent-sessions
  https://www.kaggle.com/code/danielhanchen/gemma-3n-4b-multimodal-finetuning-inference

公开要点与自研取舍：
- Session = 按时间排列的 Events + 会话内 State；State 用 user:/app:/temp: 前缀分区；
- 上下文压缩按 compaction_interval 触发，并保留最近 overlap_size 条原始事件；
- 被压缩的旧事件不静默丢弃：返回 archived_events 供审计与持久化，活动上下文只保留一条摘要事件；
- temp: 状态只在当前会话有效，不进入可持久化快照，也不随显式跨会话共享复制；
- 未提供摘要器时使用确定性的摘录摘要（不冒充 LLM 语义总结），摘要器失败时回退并记录错误。

本模块只提供会话上下文工具，不接入线上对话默认路径；是否启用压缩、如何传摘要器由调用方决定。
"""
from __future__ import annotations

import copy
import json
from collections import Counter
from typing import Any, Callable, Optional

STATE_PREFIXES = ("user:", "app:", "temp:")
PERSISTABLE_PREFIXES = ("user:", "app:")
_SUMMARY_ROLE = "system"
_SUMMARY_KIND = "compaction_summary"


def _normalize_event(event: Any) -> dict:
    """复制一条事件并保证 role/content 可读；不修改调用方对象。"""
    if not isinstance(event, dict):
        raise ValueError("event 必须是 dict")
    role = event.get("role") or event.get("kind")
    if not role:
        raise ValueError("event 必须包含 role 或 kind")
    role = str(role).strip()
    if not role:
        raise ValueError("event.role 不能为空")
    content = event.get("content", "")
    if content is None:
        content = ""
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)
    out = copy.deepcopy(event)
    out["role"] = role
    out["content"] = content
    return out


def _event_text(event: dict) -> str:
    """抽取事件的可读文本用于确定性摘要；不回显大段二进制/结构。"""
    content = str(event.get("content") or "").strip()
    if content:
        return content
    for key in ("text", "message", "tool", "name", "args", "arguments", "result"):
        if key in event and event[key] not in (None, ""):
            val = event[key]
            if isinstance(val, str):
                return val.strip()
            return json.dumps(val, ensure_ascii=False, sort_keys=True, default=str)
    return json.dumps(event, ensure_ascii=False, sort_keys=True, default=str)


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text, False
    suffix = " ...[truncated]"
    keep = max(0, limit - len(suffix))
    return text[:keep].rstrip() + suffix, True


def _deterministic_summary(events: list[dict], max_chars: int) -> str:
    counts = Counter(e["role"] for e in events)
    role_part = "、".join(f"{role}×{n}" for role, n in sorted(counts.items()))
    lines = [f"压缩了 {len(events)} 条历史事件（{role_part}）。"]
    per_event = max(24, min(120, max_chars // max(1, len(events) + 1)))
    for e in events:
        text = _event_text(e).replace("\n", " ").strip()
        if len(text) > per_event:
            text = text[: max(0, per_event - 1)].rstrip() + "…"
        lines.append(f"- {e['role']}: {text}")
    return "\n".join(lines)


def compact_events(
    events: list[dict],
    *,
    compaction_interval: int = 6,
    overlap_size: int = 2,
    max_summary_chars: int = 800,
    summarizer: Optional[Callable[[list[dict]], str]] = None,
) -> dict:
    """按阈值压缩会话事件，保留最近 overlap_size 条原始事件。

    参数：
      events: 按时间顺序排列的事件列表，每条至少含 role 或 kind；
      compaction_interval: 达到该事件数才触发压缩（>=2）；
      overlap_size: 压缩后原样保留的最近事件数（>=0 且小于 interval）；
      max_summary_chars: 摘要事件正文的最大字符数（>=32）；
      summarizer: 可选，接收旧事件列表并返回摘要字符串的回调；不传则用确定性摘录摘要。

    返回：
      {"events": 活动事件列表, "archived_events": 被压缩的原始事件副本,
       "compacted": 是否触发, "stats": {...}}
    未触发时 events 为输入事件的副本，archived_events 为空。调用方如需“不删除旧事件”，
    应把 archived_events 与活动 events 一并持久化；本函数不自行写盘。
    """
    if not isinstance(events, (list, tuple)):
        raise ValueError("events 必须是列表")
    interval = int(compaction_interval)
    overlap = int(overlap_size)
    limit = int(max_summary_chars)
    if interval < 2:
        raise ValueError("compaction_interval 必须 >= 2")
    if overlap < 0 or overlap >= interval:
        raise ValueError("overlap_size 必须满足 0 <= overlap_size < compaction_interval")
    if limit < 32:
        raise ValueError("max_summary_chars 必须 >= 32")

    normalized = [_normalize_event(e) for e in events]
    if len(normalized) < interval:
        return {
            "events": normalized,
            "archived_events": [],
            "compacted": False,
            "stats": {
                "event_count_before": len(normalized),
                "event_count_after": len(normalized),
                "compacted_count": 0,
                "overlap_kept": 0,
                "triggered": False,
                "method": None,
                "truncated": False,
                "summarizer_error": None,
            },
        }

    cut = len(normalized) - overlap
    older = normalized[:cut]
    recent = normalized[cut:]
    method = "deterministic_extractive"
    summarizer_error = None
    summary_text: Any
    if summarizer is not None:
        try:
            summary_text = summarizer(copy.deepcopy(older))
            if not isinstance(summary_text, str) or not summary_text.strip():
                raise ValueError("summarizer 返回空摘要")
            method = "custom"
        except Exception as exc:  # noqa: BLE001 - 回退必须保留原因供审计
            summarizer_error = f"{type(exc).__name__}: {exc}"
            summary_text = _deterministic_summary(older, limit)
    else:
        summary_text = _deterministic_summary(older, limit)

    summary_text, truncated = _truncate(summary_text, limit)
    summary_event = {
        "role": _SUMMARY_ROLE,
        "kind": _SUMMARY_KIND,
        "content": summary_text,
        "meta": {
            "compacted_count": len(older),
            "overlap_kept": len(recent),
            "summary_of_roles": dict(Counter(e["role"] for e in older)),
            "summary_of_ids": [e.get("id") for e in older if e.get("id") is not None],
            "method": method,
            "truncated": truncated,
        },
    }
    active = [summary_event] + [copy.deepcopy(e) for e in recent]
    return {
        "events": active,
        "archived_events": [copy.deepcopy(e) for e in older],
        "compacted": True,
        "stats": {
            "event_count_before": len(normalized),
            "event_count_after": len(active),
            "compacted_count": len(older),
            "overlap_kept": len(recent),
            "triggered": True,
            "method": method,
            "truncated": truncated,
            "summarizer_error": summarizer_error,
        },
    }


def _validate_state_key(key: Any) -> str:
    if not isinstance(key, str) or not key:
        raise ValueError("state key 必须是非空字符串")
    if not key.startswith(STATE_PREFIXES):
        raise ValueError("state key 必须以 user:/app:/temp: 开头")
    prefix, _, suffix = key.partition(":")
    if not suffix.strip():
        raise ValueError("state key 的冒号后内容不能为空")
    return key


def _json_copy(value: Any, name: str = "value") -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是可 JSON 序列化的有限值") from exc


class SessionState:
    """按会话隔离的键值便签（scratchpad），带前缀分区与显式跨会话共享。

    - user:/app: 状态可持久化；temp: 只在本会话内有效；
    - 每个实例绑定一个 session_id，互不自动共享；
    - share_to() 是唯一的显式共享入口，只复制可持久化键，跳过 temp: 键并报告；
    - get()/snapshot() 返回深拷贝，调用方修改返回值不会污染内部状态。
    """

    def __init__(self, session_id: str, values: Optional[dict[str, Any]] = None):
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id 不能为空")
        self.session_id = sid
        self._values: dict[str, Any] = {}
        if values is not None:
            if not isinstance(values, dict):
                raise ValueError("values 必须是 dict")
            for key, value in values.items():
                self.set(key, value)

    def set(self, key: str, value: Any) -> None:
        self._values[_validate_state_key(key)] = _json_copy(value)

    def get(self, key: str, default: Any = None) -> Any:
        _validate_state_key(key)
        if key not in self._values:
            return default
        return copy.deepcopy(self._values[key])

    def delete(self, key: str) -> bool:
        _validate_state_key(key)
        if key not in self._values:
            return False
        del self._values[key]
        return True

    def keys(self, prefix: Optional[str] = None) -> list[str]:
        if prefix is not None:
            if prefix not in STATE_PREFIXES:
                raise ValueError("prefix 必须是 user:/app:/temp: 之一")
            return sorted(k for k in self._values if k.startswith(prefix))
        return sorted(self._values)

    def snapshot(self, *, include_temp: bool = True) -> dict[str, Any]:
        if include_temp:
            return copy.deepcopy(self._values)
        return {k: copy.deepcopy(v) for k, v in self._values.items()
                if k.startswith(PERSISTABLE_PREFIXES)}

    def export_persistable(self) -> dict[str, Any]:
        """导出可持久化快照：temp: 不进入快照，user:/app: 原样保留。"""
        return {
            "session_id": self.session_id,
            "values": self.snapshot(include_temp=False),
        }

    def to_persistable_json(self) -> str:
        return json.dumps(self.export_persistable(), ensure_ascii=False, sort_keys=True, allow_nan=False)

    @classmethod
    def from_persistable(cls, payload: Any) -> "SessionState":
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError as exc:
                raise ValueError("持久化快照 JSON 解析失败") from exc
        if not isinstance(payload, dict):
            raise ValueError("持久化快照必须是 dict")
        sid = payload.get("session_id")
        values = payload.get("values")
        if not isinstance(values, dict):
            raise ValueError("持久化快照缺少 values")
        for key in values:
            if str(key).startswith("temp:"):
                raise ValueError("持久化快照不允许包含 temp: 状态")
        return cls(sid, values)

    def share_to(self, target: "SessionState", keys: Optional[list[str]] = None) -> dict:
        """显式把状态复制到另一个会话；temp: 键不共享，缺失键单独报告。"""
        if not isinstance(target, SessionState):
            raise TypeError("target 必须是 SessionState")
        if keys is not None:
            for key in keys:
                _validate_state_key(key)
        candidates = sorted(self._values) if keys is None else list(keys)
        shared: list[str] = []
        skipped_temp: list[str] = []
        missing: list[str] = []
        for key in candidates:
            if key.startswith("temp:"):
                skipped_temp.append(key)
                continue
            if key not in self._values:
                missing.append(key)
                continue
            target.set(key, self._values[key])
            shared.append(key)
        return {"shared": shared, "skipped_temp": skipped_temp, "missing": missing}


__all__ = ["STATE_PREFIXES", "PERSISTABLE_PREFIXES", "compact_events", "SessionState"]
