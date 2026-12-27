"""自研答案后处理：只做格式层，绝不猜内容、绝不改身份。

方法来源：《多模态大模型：从理论到实践》12.2.3 列出五类后处理手段——分词拼接、置信度过滤、
多候选合并、上下文对齐、异常检测。**只取这五类思路，不采用书中任何代码**（书中是 FastAPI +
随机模拟推断的示例），本文件为纯标准库自研实现。

红线（与本项目口径一致）：
- 不调用任何外部/第三方模型，不生成原文里没有的答案内容；
- 不改写身份表述、不把"我不是 Amika"粉饰成"我是 Amika"；
- 输出被判定为退化（乱码/重复/超长）时只允许**截断或清空并标记**，不允许替换成一个编造的答案。
因此它的正确用法是"提升可读性与稳定性"，不是"提升准确率"。评测里两者分开报。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional, Sequence

MAX_CHARS_DEFAULT = 200

_CJK_RANGES = ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0x3040, 0x30FF))
_PUNCT_OK = set("，。、！？；：“”‘’（）《》【】—…·「」〈〉,.!?;:'\"-+/=%()[]{}<>@#$&*_~`|\\^　 ")
_ASCII_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def _is_clean_char(ch: str) -> bool:
    if ch in _ASCII_OK or ch in _PUNCT_OK:
        return True
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def gibberish_ratio(text: str) -> float:
    """非常用字符（控制符、私用区、异体乱码）占比，用来做异常检测。"""
    if not text:
        return 0.0
    bad = sum(0 if _is_clean_char(ch) else 1 for ch in text)
    return round(bad / len(text), 4)


def normalize_text(text: str) -> str:
    """去控制字符、压空白、压重复标点。不改动任何实词。"""
    if not text:
        return ""
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf") and ch not in "\n\t ":
            continue
        out.append(" " if ch == "\n" or ch == "\t" else ch)
    s = "".join(out)
    s = re.sub(r"[ \u3000]+", " ", s).strip()
    s = re.sub(r"([，。、！？；：,.!?;:])\1{1,}", r"\1", s)
    return s


def collapse_repetition(text: str, sizes: Iterable[int] = (1, 2, 3), keep: int = 2) -> tuple[str, int]:
    """把连续重复 ≥4 次的片段压到 keep 次，返回 (新文本, 压缩次数)。"""
    s = text
    hits = 0
    for size in sizes:
        i = 0
        out = []
        while i < len(s):
            piece = s[i:i + size]
            if len(piece) < size:
                out.append(s[i:])
                break
            n = 1
            while s[i + n * size:i + (n + 1) * size] == piece:
                n += 1
            if n >= 4:
                out.append(piece * keep)
                hits += 1
                i += n * size
            else:
                out.append(s[i:i + size])
                i += size
        s = "".join(out)
    return s, hits


def has_ngram_repetition(text: str, k: int = 4) -> bool:
    for size in (1, 2, 3, 4):
        for i in range(0, max(0, len(text) - size * k + 1)):
            piece = text[i:i + size]
            if piece and piece * k in text:
                return True
    return False


def dedupe_candidates(candidates: Sequence[str]) -> list[str]:
    """去重（按归一化文本），保留原始顺序。"""
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        key = normalize_text(c)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def filter_by_confidence(candidates: Sequence[str], confidences: Sequence[float],
                         threshold: float = 0.3, top_k: int = 5) -> tuple[list[str], int]:
    """置信度过滤 + Top-K；返回 (保留候选, 被丢弃的条数)。"""
    pairs = [(c, float(p)) for c, p in zip(candidates, confidences)]
    kept = [c for c, p in pairs if p >= threshold]
    dropped = len(pairs) - len(kept)
    kept.sort(key=lambda c: -dict((c, p) for c, p in pairs)[c])
    return kept[:top_k], dropped


def vote_merge(candidates: Sequence[str]) -> Optional[str]:
    """多候选合并：按归一化文本投票，平票取更短的（简洁优先）。"""
    counts: dict[str, int] = {}
    keep: dict[str, str] = {}
    for c in candidates:
        key = normalize_text(c)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        if key not in keep or len(c) < len(keep[key]):
            keep[key] = c
    if not counts:
        return None
    best = sorted(counts.items(), key=lambda kv: (-kv[1], len(kv[0])))[0][0]
    return keep[best]


def postprocess(raw: str, *, candidates: Optional[Sequence[str]] = None,
                confidences: Optional[Sequence[float]] = None, threshold: float = 0.3,
                top_k: int = 5, max_chars: int = MAX_CHARS_DEFAULT,
                max_gibberish: float = 0.35) -> dict:
    """把模型原始输出整理成可读答案；返回处理后的文本与执行过的动作/标记。

    参数 candidates/confidences 存在时先做"去重 → 置信度过滤 → 投票合并"，再统一做
    "归一化 → 重复压缩 → 超长截断 → 乱码/空判定"。任何一步都不会新增内容。
    """
    actions: list[str] = []
    flags: list[str] = []
    text = raw or ""

    if candidates:
        deduped = dedupe_candidates(list(candidates))
        if len(deduped) != len(candidates):
            actions.append("dedupe")
        if confidences is not None:
            kept, dropped = filter_by_confidence(deduped, confidences, threshold, top_k)
            if dropped:
                actions.append(f"conf_filter:{dropped}")
            deduped = kept
        merged = vote_merge(deduped) if deduped else None
        if merged is not None:
            actions.append("vote_merge")
            text = merged

    norm = normalize_text(text)
    if norm != text:
        actions.append("normalize")
    text = norm

    text, collapsed = collapse_repetition(text)
    if collapsed:
        actions.append(f"collapse_repeat:{collapsed}")
        flags.append("repetition")
    elif has_ngram_repetition(text):
        flags.append("repetition")

    if len(text) > max_chars:
        text = text[:max_chars]
        actions.append(f"truncate:{max_chars}")
        flags.append("too_long")

    g = gibberish_ratio(text)
    if g > max_gibberish:
        flags.append("gibberish")
        actions.append("drop_gibberish")
        text = ""
    if not text.strip():
        flags.append("empty")

    return {"text": text, "actions": actions, "flags": flags, "gibberish_ratio": g,
            "raw_chars": len(raw or ""), "chars": len(text)}