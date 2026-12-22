"""同传/会议模块的公共数据结构。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    seq: int
    t_start: float = 0.0
    t_end: float = 0.0
    source_text: str = ""
    translated_text: str = ""
    speaker: str = ""
    source_lang: str = ""
    confidence: float = 1.0
    uncertain: bool = False
    corrected: bool = False
    important: bool = False

    def to_dict(self) -> dict:
        return {
            "seq": self.seq, "t_start": self.t_start, "t_end": self.t_end,
            "source_text": self.source_text, "translated_text": self.translated_text,
            "speaker": self.speaker, "source_lang": self.source_lang,
            "confidence": self.confidence, "uncertain": self.uncertain,
            "corrected": self.corrected, "important": self.important,
        }


@dataclass
class AsrSegment:
    t_start: float
    t_end: float
    text: str
    confidence: float = 1.0


@dataclass
class TranslationResult:
    text: str
    confidence: float = 1.0
    uncertain: bool = False
    notes: list[str] = field(default_factory=list)
    back_translation: str = ""
    model: str = ""

    def to_dict(self) -> dict:
        return {
            "text": self.text, "confidence": self.confidence, "uncertain": self.uncertain,
            "notes": list(self.notes), "back_translation": self.back_translation, "model": self.model,
        }


class InterpretError(Exception):
    """同传/会议模块通用错误。"""