"""一场会议/一次同传会话：逐句翻译入库、人工修正、术语写回、纪要生成、导出与写入长期记忆。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from ..i18n import I18n
from ..selfmodel.memory_store import MemoryStore
from .export import ExportError, export_docx, render_markdown, write_markdown
from .minutes import MinutesGenerator
from .models import AsrSegment, Segment
from .translator import TranslationError, same_language


class MeetingSession:
    def __init__(self, store: MemoryStore, *, title: str = "", source_lang: str = "auto",
                 target_lang: str = "zh-CN", mode: str = "standard", translator=None,
                 minutes_generator: Optional[MinutesGenerator] = None,
                 export_dir: Optional[str | Path] = None, i18n: Optional[I18n] = None,
                 context_provider: Optional[Callable[[str], str]] = None):
        self.store = store
        self.title = title or f"Meeting {datetime.now():%Y-%m-%d %H:%M}"
        self.source_lang = source_lang or "auto"
        self.target_lang = target_lang or "zh-CN"
        self.mode = mode or "standard"
        self.translator = translator
        self.minutes_generator = minutes_generator
        self.export_dir = Path(export_dir) if export_dir else None
        self.i18n = i18n
        # 高精度 / 混合模式：为本句检索长期记忆作为术语上下文（None 表示不启用领域记忆）
        self.context_provider = context_provider
        self.meeting_id = store.create_meeting(
            self.title, source_lang=self.source_lang, target_lang=self.target_lang, mode=self.mode
        )
        self._segments: dict[int, Segment] = {}
        self.finalized = False
        self.last_errors: list[str] = []

    @property
    def segments(self) -> list[Segment]:
        return [self._segments[k] for k in sorted(self._segments)]

    # ------------------------------------------------------------------ 逐句
    def add_segment(self, source_text: str, *, t_start: float = 0.0, t_end: float = 0.0,
                    speaker: str = "", source_lang: str = "", confidence: float = 1.0,
                    seq: Optional[int] = None) -> Segment:
        source_text = (source_text or "").strip()
        seq = int(seq) if seq is not None else ((max(self._segments) + 1) if self._segments else 1)
        translated = ""
        uncertain = False
        final_conf = float(confidence)
        if source_text and self.translator is not None:
            src = source_lang or self.source_lang
            if same_language(src, self.target_lang):
                translated = source_text
            else:
                try:
                    context = ""
                    if self.context_provider is not None:
                        try:
                            context = str(self.context_provider(source_text) or "")
                        except Exception:
                            context = ""
                    if context:
                        try:
                            result = self.translator.translate(
                                source_text, target_lang=self.target_lang, source_lang=src, context=context
                            )
                        except TypeError:
                            # 兼容只接受三个参数的旧翻译器 / 测试替身
                            result = self.translator.translate(
                                source_text, target_lang=self.target_lang, source_lang=src
                            )
                    else:
                        result = self.translator.translate(
                            source_text, target_lang=self.target_lang, source_lang=src
                        )
                    translated = result.text
                    uncertain = bool(result.uncertain)
                    final_conf = min(float(confidence), float(result.confidence))
                except TranslationError as exc:
                    uncertain = True
                    final_conf = min(final_conf, 0.3)
                    self.last_errors.append(str(exc))
        seg = Segment(
            seq=seq, t_start=float(t_start), t_end=float(t_end), source_text=source_text,
            translated_text=translated, speaker=speaker or "", source_lang=source_lang or "",
            confidence=round(final_conf, 2), uncertain=uncertain,
        )
        self.store.add_segment(
            self.meeting_id, seg.seq, t_start=seg.t_start, t_end=seg.t_end, speaker=seg.speaker,
            source_lang=seg.source_lang, source_text=seg.source_text,
            translated_text=seg.translated_text, confidence=seg.confidence,
            uncertain=seg.uncertain, corrected=seg.corrected, important=seg.important,
        )
        self._segments[seq] = seg
        return seg

    def add_asr_segments(self, asr_segments: Iterable[AsrSegment], *, source_lang: str = "",
                         speaker: str = "") -> list[Segment]:
        out: list[Segment] = []
        for item in asr_segments:
            text = (item.text or "").strip()
            if not text:
                continue
            out.append(self.add_segment(
                text, t_start=item.t_start, t_end=item.t_end, speaker=speaker,
                source_lang=source_lang, confidence=getattr(item, "confidence", 1.0),
            ))
        return out

    # ------------------------------------------------------------------ 人工修正
    def correct_segment(self, seq: int, *, source_text: Optional[str] = None,
                        translated_text: Optional[str] = None, add_glossary: bool = False,
                        glossary_lang: Optional[str] = None) -> Segment:
        if seq not in self._segments:
            raise KeyError(f"找不到第 {seq} 句")
        if source_text is None and translated_text is None:
            raise ValueError("source_text 与 translated_text 至少提供一个")
        seg = self._segments[seq]
        if source_text is not None:
            seg.source_text = source_text.strip()
        if translated_text is not None:
            seg.translated_text = translated_text.strip()
        seg.corrected = True
        seg.uncertain = False
        seg.confidence = 1.0
        self.store.update_segment(
            self.meeting_id, seq, source_text=seg.source_text,
            translated_text=seg.translated_text, corrected=True, uncertain=False, confidence=1.0,
        )
        if add_glossary and seg.source_text and seg.translated_text:
            self.store.upsert_term(seg.source_text, seg.translated_text,
                                   lang=glossary_lang or self.target_lang)
        return seg

    def mark_important(self, seq: int, important: bool = True) -> bool:
        if seq not in self._segments:
            raise KeyError(f"找不到第 {seq} 句")
        self._segments[seq].important = important
        return self.store.update_segment(self.meeting_id, seq, important=important)

    # ------------------------------------------------------------------ 导出
    def _default_export_path(self, suffix: str) -> Path:
        base = self.export_dir or (Path.cwd() / "output" / "meetings")
        return Path(base) / f"{self.meeting_id}{suffix}"

    def export(self, fmt: str = "md", path: Optional[str | Path] = None) -> Path:
        meeting = self.store.get_meeting(self.meeting_id) or {}
        minutes = meeting.get("minutes") or {}
        segments = meeting.get("segments") or []
        if fmt == "docx":
            out = Path(path) if path else self._default_export_path(".docx")
            return export_docx(out, minutes, segments, title=self.title, i18n=self.i18n)
        out = Path(path) if path else self._default_export_path(".md")
        content = render_markdown(minutes, segments, title=self.title, i18n=self.i18n)
        return write_markdown(out, content)

    # ------------------------------------------------------------------ 结束
    def finalize(self, *, title: Optional[str] = None, generate_minutes: bool = True,
                 export: bool = True, formats: tuple[str, ...] = ("md",),
                 write_memory: bool = True) -> dict:
        if title:
            self.title = title
        meeting = self.store.get_meeting(self.meeting_id) or {}
        segments = meeting.get("segments") or []
        minutes = None
        if generate_minutes:
            generator = self.minutes_generator or MinutesGenerator(None)
            minutes = generator.generate(
                self.title, segments, source_lang=self.source_lang, target_lang=self.target_lang
            )
            self.store.set_meeting_minutes(self.meeting_id, minutes)
        self.store.finalize_meeting(self.meeting_id, minutes)
        self.finalized = True

        exports: list[str] = []
        export_errors: list[str] = []
        if export:
            for fmt in formats:
                try:
                    exports.append(str(self.export(fmt)))
                except ExportError as exc:
                    export_errors.append(str(exc))

        memory_id = None
        if write_memory and minutes is not None:
            memory_id = self.write_to_memory(minutes)

        return {
            "meeting_id": self.meeting_id,
            "title": self.title,
            "mode": self.mode,
            "minutes": minutes,
            "segments": segments,
            "exports": exports,
            "export_errors": export_errors,
            "memory_id": memory_id,
            "translation_errors": list(self.last_errors),
        }

    def write_to_memory(self, minutes: Optional[dict] = None) -> Optional[int]:
        if minutes is None:
            meeting = self.store.get_meeting(self.meeting_id) or {}
            minutes = meeting.get("minutes") or {}
        parts: list[str] = []
        if minutes.get("summary"):
            parts.append(f"摘要: {minutes['summary']}")
        if minutes.get("decisions"):
            parts.append("决议:\n" + "\n".join(f"- {d}" for d in minutes["decisions"]))
        if minutes.get("todos"):
            todo_lines = []
            for item in minutes["todos"]:
                if isinstance(item, dict):
                    todo_lines.append(f"- {item.get('task', '')} {item.get('owner', '')} {item.get('deadline', '')}".strip())
                else:
                    todo_lines.append(f"- {item}")
            parts.append("待办:\n" + "\n".join(todo_lines))
        if not parts:
            return None
        return self.store.add_memory(
            "\n\n".join(parts), title=self.title, kind="meeting",
            source=f"meeting:{self.meeting_id}", tags=["meeting", self.target_lang],
        )

    def ask(self, question: str, k: int = 5) -> list[dict]:
        """在本场会议的逐句记录里检索（用于会后问答）。"""
        return self.store.search_meeting_segments(question, k=k, meeting_id=self.meeting_id)