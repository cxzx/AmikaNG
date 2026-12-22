"""会后结构化纪要：优先让本地/远端 LLM 生成 JSON，失败时退回规则抽取（不依赖网络）。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Optional

MINUTE_KEYS = ("topic", "time", "participants", "agenda", "discussion", "decisions", "todos", "risks", "summary")


def _field(seg: Any, key: str, default: Any = "") -> Any:
    if isinstance(seg, dict):
        return seg.get(key, default)
    return getattr(seg, key, default)


def format_time(seconds: float) -> str:
    seconds = max(0, int(round(float(seconds or 0))))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def empty_minutes(title: str = "") -> dict:
    return {
        "topic": title or "", "time": "", "participants": [], "agenda": [],
        "discussion": [], "decisions": [], "todos": [], "risks": [], "summary": "",
    }


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if isinstance(item, dict):
                text = item.get("text") or item.get("task") or item.get("item") or ""
                if text:
                    out.append(str(text).strip())
            elif item is not None and str(item).strip():
                out.append(str(item).strip())
        return out
    return [str(value)]


def _as_todos(value: Any) -> list[dict]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    out: list[dict] = []
    for item in value if isinstance(value, (list, tuple)) else [value]:
        if isinstance(item, dict):
            out.append({
                "owner": str(item.get("owner") or item.get("负责人") or "").strip(),
                "task": str(item.get("task") or item.get("item") or item.get("任务") or "").strip(),
                "deadline": str(item.get("deadline") or item.get("due") or item.get("期限") or "").strip(),
            })
        elif str(item).strip():
            out.append({"owner": "", "task": str(item).strip(), "deadline": ""})
    return [t for t in out if t["task"] or t["owner"]]


def normalize_minutes(data: Any, title: str = "") -> dict:
    base = empty_minutes(title)
    if not isinstance(data, dict):
        return base
    base["topic"] = str(data.get("topic") or data.get("主题") or title or "").strip()
    base["summary"] = str(data.get("summary") or data.get("摘要") or "").strip()
    base["time"] = str(data.get("time") or data.get("时间") or "").strip()
    base["participants"] = _as_str_list(data.get("participants") or data.get("参与人"))
    base["agenda"] = _as_str_list(data.get("agenda") or data.get("议程"))
    base["discussion"] = _as_str_list(data.get("discussion") or data.get("discussion_points") or data.get("讨论要点"))
    base["decisions"] = _as_str_list(data.get("decisions") or data.get("决议"))
    base["risks"] = _as_str_list(data.get("risks") or data.get("风险"))
    base["todos"] = _as_todos(data.get("todos") or data.get("todos_list") or data.get("待办事项"))
    return base


def build_transcript(segments, *, include_translation: bool = True, max_chars: int = 16000) -> str:
    lines: list[str] = []
    for seg in segments:
        start = float(_field(seg, "t_start", 0.0) or 0.0)
        speaker = str(_field(seg, "speaker", "") or "").strip() or "Speaker"
        source = str(_field(seg, "source_text", "") or "").strip()
        translated = str(_field(seg, "translated_text", "") or "").strip()
        text = f"[{format_time(start)}] {speaker}: {source}"
        if include_translation and translated and translated != source:
            text += f"\n    → {translated}"
        lines.append(text)
    out = "\n".join(lines)
    if max_chars and len(out) > max_chars:
        out = out[:max_chars] + "\n...(transcript truncated)"
    return out


def computed_time(segments) -> str:
    """用逐句时间戳算出真实的会议时间范围（不依赖 LLM，防止它编造日期）。"""
    starts: list[float] = []
    ends: list[float] = []
    for seg in segments or []:
        try:
            starts.append(float(_field(seg, "t_start", 0.0) or 0.0))
            ends.append(float(_field(seg, "t_end", 0.0) or 0.0))
        except (TypeError, ValueError):
            continue
    if not starts:
        return ""
    date_part = datetime.now().strftime("%Y-%m-%d")
    return f"{date_part} {format_time(min(starts))} – {format_time(max(ends))}"


_HEURISTIC_TODO_HINTS = (
    "需要", "负责", "请", "待办", "安排", "记得", "必须", "截止", "之前完成", "跟进",
    "need to", "action", "todo", "follow up", "must ", "should ", "deadline",
    "нужно", "надо", "сделать", "ответственн", "срок", "дедлайн",
)


class MinutesGenerator:
    """生成结构化会议纪要。router 为空或失败时使用规则抽取兜底。"""

    def __init__(self, router=None, *, model: Optional[str] = None,
                 max_tokens: int = 1500, temperature: float = 0.2):
        self.router = router
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    # ------------------------------------------------------------------ LLM
    def _llm(self, title: str, segments, target_lang: str) -> dict:
        transcript = build_transcript(segments)
        system = (
            "You are a meticulous meeting secretary. Read the transcript and output STRICT JSON only "
            "(no markdown fences, no extra text) with exactly these keys: "
            "topic (string), time (string), participants (array of strings), agenda (array of strings), "
            "discussion (array of strings), decisions (array of strings), "
            "todos (array of objects with owner, task, deadline), risks (array of strings), summary (string). "
            f"Write the content in the language {target_lang or 'zh-CN'}. "
            "Only use facts present in the transcript; never invent numbers, names or decisions. "
            "If a field has no content, use an empty array (or empty string for topic/time/summary)."
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Meeting title: {title}\n\nTranscript:\n{transcript}"},
        ]
        result = self.router.chat(messages, model=self.model, max_tokens=self.max_tokens,
                                  temperature=self.temperature)
        content = (getattr(result, "content", "") or "").strip()
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("LLM 输出不是 JSON")
        data = json.loads(content[start:end + 1])
        minutes = normalize_minutes(data, title)
        real_time = computed_time(segments)
        if real_time:
            minutes["time"] = real_time  # LLM 容易编造日期，时间范围一律用真实时间戳覆盖
        return minutes

    # ------------------------------------------------------------------ 规则兜底
    @staticmethod
    def _heuristic(title: str, segments) -> dict:
        base = empty_minutes(title)
        speakers: list[str] = []
        discussion: list[str] = []
        todos: list[dict] = []
        t_min = None
        t_max = None
        for seg in segments:
            speaker = str(_field(seg, "speaker", "") or "").strip()
            if speaker and speaker not in speakers:
                speakers.append(speaker)
            start = float(_field(seg, "t_start", 0.0) or 0.0)
            end = float(_field(seg, "t_end", 0.0) or 0.0)
            t_min = start if t_min is None else min(t_min, start)
            t_max = end if t_max is None else max(t_max, end)
            text = (str(_field(seg, "translated_text", "") or "").strip()
                    or str(_field(seg, "source_text", "") or "").strip())
            if not text:
                continue
            if len(discussion) < 30:
                discussion.append(text)
            low = text.lower()
            if any(h in low for h in _HEURISTIC_TODO_HINTS):
                deadline = ""
                m = re.search(r"\b(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}:\d{2}|(?:周|星期)[一二三四五六日天]|明天|下周|next week|tomorrow)\b", text, re.IGNORECASE)
                if m:
                    deadline = m.group(1)
                todos.append({"owner": speaker, "task": text[:200], "deadline": deadline})
        base["participants"] = speakers
        if segments:
            base["time"] = computed_time(segments)
        base["discussion"] = discussion
        base["todos"] = todos[:20]
        if discussion:
            base["summary"] = discussion[0][:300]
        return base

    # ------------------------------------------------------------------ 入口
    def generate(self, title: str, segments, *, source_lang: str = "auto",
                 target_lang: str = "zh-CN") -> dict:
        segments = list(segments or [])
        if self.router is not None:
            try:
                minutes = self._llm(title, segments, target_lang)
                minutes["_generated_by"] = "llm"
                return minutes
            except Exception as exc:  # noqa: BLE001 - 任何失败都退回规则抽取
                minutes = self._heuristic(title, segments)
                minutes["_generated_by"] = f"heuristic ({type(exc).__name__})"
                return minutes
        minutes = self._heuristic(title, segments)
        minutes["_generated_by"] = "heuristic"
        return minutes