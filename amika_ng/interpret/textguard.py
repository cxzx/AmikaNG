"""受保护片段（数字、日期、金额、编号、术语）占位与还原，避免翻译时丢失或篡改关键信息。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

_EN_MONTHS = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
              r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?")
_RU_MONTHS = r"(?:январ[яь]|феврал[яь]|марта|апрел[яь]|мая|июн[яь]|июл[яь]|августа|сентябр[яь]|октябр[яь]|ноябр[яь]|декабр[яь])"

# 按优先级排列：越具体越先匹配（日期/金额/时间/百分比在普通数字之前）
_PROTECTED_PATTERNS = [
    r"https?://[^\s，。；;]+",
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
    r"(?:[$€£¥₽]|USD|EUR|RUB|CNY|RMB)\s?\d+(?:[.,]\d+)*",
    r"\d+(?:[.,]\d+)*\s?(?:元|美元|欧元|卢布|руб\.?|₽|USD|EUR|RUB|CNY|RMB)",
    r"\d{4}\s?[-/.年]\s?\d{1,2}\s?[-/.月]\s?\d{1,2}(?:\s?日)?",
    r"\d{1,2}\s?月\s?\d{1,2}\s?日",
    rf"{_EN_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*\d{{4}})?",
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_EN_MONTHS}(?:\s*,?\s*\d{{4}})?",
    rf"\d{{1,2}}\s+{_RU_MONTHS}(?:\s+\d{{4}}(?:\s*года?|г\.)?)?",
    r"\d{1,2}:\d{2}(?::\d{2})?",
    r"\d+(?:[.,]\d+)?\s?[%％]",
    r"\d+(?:[.,]\d+)*",
    r"[A-Za-z]+[-_]?\d+(?:[A-Za-z0-9_.-]*)",  # 型号/编号，如 GTX1050 / COVID-19 / v2.1
]
_PROTECTED_RE = re.compile("|".join(f"(?:{p})" for p in _PROTECTED_PATTERNS))
_PLACEHOLDER_RE = re.compile(r"\[\[\s*(\d+)\s*\]\]")


def protected_spans(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(0)) for m in _PROTECTED_RE.finditer(text or "") if m.group(0).strip()]


def extract_protected(text: str) -> list[str]:
    return [s for _a, _b, s in protected_spans(text)]


@dataclass
class MaskResult:
    masked: str
    mapping: list[tuple[str, str]] = field(default_factory=list)  # (placeholder, replacement)

    def replacements_only(self) -> list[str]:
        return [r for _p, r in self.mapping]


def mask_text(text: str, terms: Iterable[tuple[str, str]] = ()) -> MaskResult:
    """把受保护片段和术语替换成 [[0]]、[[1]]… 占位符。

    terms: (原文术语, 目标语言译文)；命中术语时占位符还原成目标译文，保证术语一致。
    """
    text = text or ""
    spans: list[tuple[int, int, str, str]] = []  # (start, end, replacement, kind)
    for start, end, original in protected_spans(text):
        spans.append((start, end, original, "protected"))
    for term, translation in terms:
        if not term or term == translation:
            continue
        for m in re.finditer(re.escape(term), text):
            spans.append((m.start(), m.end(), translation, "term"))

    # 去重叠：按起始位置排序，优先更长 / 更具体（保护片段优先于术语）
    priority = {"protected": 0, "term": 1}
    spans.sort(key=lambda s: (s[0], priority.get(s[3], 9), -(s[1] - s[0])))
    chosen: list[tuple[int, int, str]] = []
    cursor = -1
    for start, end, repl, _kind in spans:
        if start < cursor:
            continue
        chosen.append((start, end, repl))
        cursor = end

    # 注意：替换时按字符保留非占位部分；对于术语替换，原文本片段被替换为目标译文
    out: list[str] = []
    mapping: list[tuple[str, str]] = []
    pos = 0
    for start, end, repl in chosen:
        out.append(text[pos:start])
        placeholder = f"[[{len(mapping)}]]"
        out.append(placeholder)
        mapping.append((placeholder, repl))
        pos = end
    out.append(text[pos:])
    return MaskResult("".join(out), mapping)


def restore_text(text: str, mapping: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """把占位符还原。返回 (还原后的文本, 找不到的占位符对应的原始内容列表)。"""
    restored = text or ""
    missing: list[str] = []
    for placeholder, original in mapping:
        idx = placeholder.strip("[]")
        pattern = re.compile(r"\[\[\s*" + re.escape(idx) + r"\s*\]\]")
        restored, count = pattern.subn(lambda _m, value=original: value, restored)
        if count == 0:
            missing.append(original)
    return restored, missing


def strip_placeholders(text: str) -> str:
    return _PLACEHOLDER_RE.sub("", text or "").strip()


def normalize_digits(text: str) -> str:
    """去掉数字中的分隔符和空白，用于比较关键数字是否保留。"""
    return re.sub(r"(?<=\d)[,，\s_](?=\d)", "", text or "")


def missing_numbers(source: str, translated: str) -> list[str]:
    """原句中的数字/编号在译文中没有出现（归一化后）的列表。"""
    src_nums = [normalize_digits(s) for s in extract_protected(source)]
    dst = normalize_digits(translated)
    return [s for s in src_nums if s and s not in dst]


def text_similarity(a: str, b: str) -> float:
    """字符 2-gram Jaccard 相似度，用于回译一致性粗检（0~1）。"""
    def grams(s: str) -> set[str]:
        s = re.sub(r"\s+", "", (s or "").lower())
        if len(s) < 2:
            return {s} if s else set()
        return {s[i:i + 2] for i in range(len(s) - 1)}
    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / max(1, len(ga | gb))