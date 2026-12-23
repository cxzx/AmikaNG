"""自研写作自然度与风格主核（纯 NumPy/ndarray）。

主打“生成前约束 + 生成后审计 + 保守改写 + 文风蒸馏”四段式：
- 只做可解释的规则/统计处理，不编造事实，不改动数字、引用、公式、链接与代码；
- 所有打分、句长分布、风格向量均用 ndarray 计算；
- 不依赖第三方文本库，不写入外部模型或提示词模板。

入口：
- ``scan_patterns`` / ``ai_flavor_score``：检测模板化表达与节奏单一；
- ``rewrite_natural`` / ``plain_language``：保守改写并保留事实与引用；
- ``distill_style_profile`` / ``style_audit``：从参考文本提取可复用的文风画像；
- ``enhance_prompt`` / ``writing_workflow``：生成前约束与多阶段写作流程；
- ``polish_academic``：中英文学术润色（保护数据与引用）。
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable, Iterable, Optional

import numpy as np

VERSION = "0.41.0-selfmodel-core"

# 受保护片段：数字/日期、引用、公式、链接、行内代码、DOI/ISBN、单位
_PROTECT_RE = re.compile(
    r"(```[\s\S]*?```|`[^`\n]+`|\$\$?[^$\n]+\$\$?|\\cite\{[^}]+\}|"
    r"\[[0-9,\-\s]+\]|\([A-Za-z][^()\n]{0,80},\s*(?:19|20)\d{2}[a-z]?\)|"
    r"https?://[^\s)]+|doi:\s*10\.\d{4,9}/\S+|10\.\d{4,9}/\S+|"
    r"\b(?:19|20)\d{2}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?|\b(?:19|20)\d{2}年|"
    r"\d+(?:[.,]\d+)?%?)"
)

_STOP_ZH = set("的了是在和与及对把被就也都而或着吗呢啊吧这那一个我们你们他们它们很更最已经可以从到为以于之其不没还又再才只")
_STOP_EN = {
    "the", "a", "an", "and", "or", "but", "if", "then", "than", "that", "this", "these", "those",
    "is", "are", "was", "were", "be", "been", "being", "to", "of", "in", "on", "at", "for", "with",
    "by", "from", "as", "it", "its", "we", "you", "they", "he", "she", "i", "not", "no", "do", "does",
    "did", "have", "has", "had", "will", "would", "can", "could", "should", "may", "might", "about",
    "into", "over", "after", "before", "so", "also", "very", "just", "more", "most", "some", "any",
}

# --------------------------------------------------------------------------- 规则库
_ZH_RULES: list[dict[str, Any]] = [
    {"id": "zh.empty_opening", "category": "空洞开场", "severity": 2,
     "regex": r"(在当今[^，。\n]{0,18}时代|随着[^，。\n]{0,24}的(?:不断|快速|飞速)?发展|众所周知|不可否认|不得不说)",
     "advice": "删掉时代背景铺垫，直接从具体事实或问题切入。", "replacement": ""},
    {"id": "zh.officialese", "category": "套话黑话", "severity": 2,
     "regex": r"(深度赋能|全方位赋能|多维度赋能|助力[^，。\n]{0,12}(?:发展|升级|转型)|打造[^，。\n]{0,10}新高度|"
                r"形成[^，。\n]{0,10}闭环|引领[^，。\n]{0,10}新潮流|开启[^，。\n]{0,10}新篇章|"
                r"具有重要意义|具有深远(?:影响|意义)|未来可期|让我们拭目以待)",
     "advice": "把抽象大词换成具体动作、对象和结果。", "replacement": ""},
    {"id": "zh.transition_stack", "category": "模板衔接", "severity": 1,
     "regex": r"(综上所述|总而言之|值得注意的是|需要指出的是|与此同时|首先[，,]|其次[，,]|再次[，,]|最后[，,])",
     "advice": "减少机械路标词；靠内容顺序衔接，一段最多留一个。", "replacement": ""},
    {"id": "zh.assertion", "category": "过度断言", "severity": 1,
     "regex": r"(毫无疑问|显而易见|不言而喻|毋庸置疑|必将|势必)",
     "advice": "给出依据或限定条件，避免空口断言。", "replacement": ""},
    {"id": "zh.translationese", "category": "翻译腔", "severity": 1,
     "regex": r"(从某种意义上(?:说|来看)|对于[^，。\n]{0,14}而言|在[^，。\n]{0,14}的背景下|作为一个[^，。\n]{0,10}的)",
     "advice": "改成中文常用说法，缩短介词框架。", "replacement": ""},
    {"id": "zh.hollow_ending", "category": "模板结尾", "severity": 2,
     "regex": r"(总而言之，?让我们|让我们一起|共同见证|相信在不久的将来|未来一定会更好)",
     "advice": "用具体结论、下一步或可验证指标收尾。", "replacement": ""},
    {"id": "zh.blacktalk", "category": "套话黑话", "severity": 1,
     "regex": r"(抓手|闭环|生态位|生态化反|降本增效|提质增效|心智占领|组合拳|新范式|底层逻辑)",
     "advice": "换成读者能直接理解的具体名词。", "replacement": ""},
    {"id": "zh.cliche_pair", "category": "对仗套路", "severity": 1,
     "regex": r"(不仅[^，。\n]{1,18}而且|既[^，。\n]{1,18}又|不是[^，。\n]{1,18}而是)",
     "advice": "拆成直陈句，不要为了对称硬凑两半。", "replacement": ""},
]

_EN_RULES: list[dict[str, Any]] = [
    {"id": "en.empty_opening", "category": "空洞开场", "severity": 2,
     "regex": r"\b(in today's (?:fast-paced|ever-changing|modern) world|in the realm of|it is important to note that|"
              r"it's important to note that|it is worth noting that|it's worth noting that|when it comes to)\b",
     "advice": "Start with the concrete claim instead of a framing phrase.", "replacement": ""},
    {"id": "en.hype", "category": "夸张套话", "severity": 2,
     "regex": r"\b(game[- ]changer|revolutionize|revolutionary|unprecedented|cutting[- ]edge|transformative|"
              r"unlock the (?:full )?potential|embark on|testament to|tapestry|navigating the landscape)\b",
     "advice": "Use a plain verb and a concrete outcome.", "replacement": ""},
    {"id": "en.filler_transition", "category": "模板衔接", "severity": 1,
     "regex": r"\b(furthermore|moreover|additionally|in conclusion|in summary|at the end of the day)\b",
     "advice": "Drop the signpost or let the next sentence carry the logic.", "replacement": ""},
    {"id": "en.overstatement", "category": "过度断言", "severity": 1,
     "regex": r"\b(undoubtedly|without a doubt|it goes without saying|needless to say|paramount|pivotal|meticulous)\b",
     "advice": "State the evidence or soften unsupported certainty.", "replacement": ""},
    {"id": "en.wordiness", "category": "冗余表达", "severity": 1,
     "regex": r"\b(due to the fact that|in order to|a wide range of|a large number of|in the event that|"
              r"has the ability to|make use of)\b",
     "advice": "Prefer the shorter equivalent.", "replacement": ""},
    {"id": "en.cliche_pair", "category": "对仗套路", "severity": 1,
     "regex": r"\b(not only\b[^.!?\n]{1,60}\bbut also\b|it is not\b[^.!?\n]{1,50}\bbut rather\b)",
     "advice": "Split into a direct statement.", "replacement": ""},
]

_ZH_REPLACEMENTS: list[tuple[str, str]] = [
    ("在当今这个高速发展的时代，", ""), ("在当今这个时代，", ""), ("众所周知，", ""),
    ("不可否认，", ""), ("不得不说，", ""), ("首先，", "先看"), ("其次，", "再看"),
    ("最后，", "最后"), ("综上所述，", "说到底，"), ("总而言之，", "总的来说，"),
    ("总而言之", "总的来说"), ("值得注意的是，", "还要注意，"), ("需要指出的是，", "这里要说明，"),
    ("与此同时，", "同时，"), ("此外，", "另外，"), ("然而，", "不过，"), ("因此，", "所以，"),
    ("毫无疑问，", "确实，"), ("显而易见，", "明显，"), ("不言而喻，", ""),
    ("从某种意义上来说，", ""), ("从某种意义上说，", ""), ("未来可期", "值得继续观察"),
    ("让我们拭目以待", "后面看实际结果"), ("开启新篇章", "进入新阶段"),
    ("具有深远意义", "影响会持续很久"), ("具有重要意义", "有用"), ("具有深远影响", "影响会持续很久"),
    ("深度赋能", "帮助"), ("全方位赋能", "全面帮助"), ("多维度赋能", "从多个方面帮助"),
    ("赋能", "帮助"), ("助力", "帮助"), ("打造", "做成"), ("抓手", "切入点"),
    ("闭环", "完整流程"), ("多维度", "多个方面"), ("全方位", "全面"), ("无缝", "顺畅"),
    ("极致", "到位"), ("底层逻辑", "根本原因"), ("新范式", "新做法"), ("组合拳", "一组措施"),
    ("降本增效", "降低成本、提高效率"), ("提质增效", "提高质量与效率"), ("心智占领", "让用户记住"),
    ("毫无疑问", "确实"), ("显而易见", "明显"), ("毋庸置疑", "无需怀疑"), ("必将", "很可能会"),
    ("势必", "很可能会"), ("不仅", "不但"), ("而且", "也"), ("不是", "并不是"), ("而是", "只是"),
]

_EN_REPLACEMENTS: list[tuple[str, str]] = [
    ("in today's fast-paced world", ""), ("in today's ever-changing world", ""),
    ("in today's modern world", ""), ("in the realm of", "in"),
    ("it is important to note that", ""), ("it's important to note that", ""),
    ("it is worth noting that", ""), ("it's worth noting that", ""),
    ("when it comes to", "for"), ("delve into", "look into"), ("delve deeper into", "look closely at"),
    ("navigating the landscape", "working through the options"), ("unlock the full potential", "get more value from"),
    ("unlock the potential", "get value from"), ("a testament to", "shows"),
    ("game-changer", "big change"), ("game changer", "big change"), ("cutting-edge", "new"),
    ("cutting edge", "new"), ("transformative", "significant"), ("revolutionize", "change"),
    ("revolutionary", "new"), ("unprecedented", "new"), ("embark on", "start"),
    ("tapestry", "mix"), ("furthermore", "also"), ("moreover", "also"), ("additionally", "also"),
    ("in conclusion", "to sum up"), ("in summary", "briefly"), ("at the end of the day", "ultimately"),
    ("due to the fact that", "because"), ("in order to", "to"), ("a wide range of", "many"),
    ("a large number of", "many"), ("in the event that", "if"), ("has the ability to", "can"),
    ("make use of", "use"), ("utilize", "use"), ("leverage", "use"), ("seamlessly", "smoothly"),
    ("robust", "solid"), ("pivotal", "key"), ("crucial", "important"), ("paramount", "most important"),
    ("meticulous", "careful"), ("holistic", "complete"), ("comprehensive", "full"), ("elevate", "improve"),
    ("foster", "build"), ("innovative", "new"), ("undoubtedly", "clearly"), ("without a doubt", "clearly"),
    ("it goes without saying that", ""), ("needless to say,", ""), ("also", "also"),
]


# --------------------------------------------------------------------------- 基础工具
def _cjk_ratio(text: str) -> float:
    s = re.sub(r"\s+", "", text or "")
    if not s:
        return 0.0
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    return cjk / len(s)


def detect_lang(text: str, lang: str = "auto") -> str:
    if lang and lang != "auto":
        low = str(lang).lower()
        if low.startswith(("zh", "cn")):
            return "zh"
        if low.startswith("en"):
            return "en"
    ratio = _cjk_ratio(text or "")
    return "zh" if ratio >= 0.18 else "en"


def _protected_spans(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(0)) for m in _PROTECT_RE.finditer(text or "")]


def _mask_protected(text: str) -> tuple[str, list[str]]:
    """把受保护片段换成等长占位符，避免改写破坏事实/引用；返回 (masked, originals)。"""
    originals: list[str] = []

    def _sub(m: re.Match) -> str:
        originals.append(m.group(0))
        return f"\ue000{len(originals) - 1}\ue001"

    return _PROTECT_RE.sub(_sub, text or ""), originals


def _unmask(text: str, originals: list[str]) -> str:
    out = text
    for i, orig in enumerate(originals):
        out = out.replace(f"\ue000{i}\ue001", orig)
    return out


def split_sentences(text: str, lang: str = "auto") -> list[str]:
    t = (text or "").strip()
    if not t:
        return []
    lg = detect_lang(t, lang)
    if lg == "zh":
        parts = re.split(r"(?<=[。！？!?；;])|\n+", t)
    else:
        parts = re.split(r"(?<=[.!?])\s+|\n+", t)
    return [p.strip() for p in parts if p.strip()]


def _sentence_lengths(sentences: list[str], lang: str) -> np.ndarray:
    if not sentences:
        return np.zeros((0,), dtype=np.float32)
    if lang == "zh":
        vals = [len(re.sub(r"[\s，。！？；：,.!?;:\"'“”‘’（）()]", "", s)) for s in sentences]
    else:
        vals = [len(re.findall(r"[A-Za-z0-9']+", s)) for s in sentences]
    return np.asarray(vals, dtype=np.float32)


def _rules_for(lang: str) -> list[dict[str, Any]]:
    return _ZH_RULES if lang == "zh" else _EN_RULES


# --------------------------------------------------------------------------- 检测与打分
def scan_patterns(text: str, lang: str = "auto") -> list[dict[str, Any]]:
    """扫描模板化/套路化表达，返回带位置、类别、严重度与建议的列表。"""
    lg = detect_lang(text, lang)
    hits: list[dict[str, Any]] = []
    for rule in _rules_for(lg):
        for m in re.finditer(rule["regex"], text or "", flags=re.IGNORECASE | re.MULTILINE):
            hits.append({
                "rule_id": rule["id"], "category": rule["category"], "phrase": m.group(0),
                "start": m.start(), "end": m.end(), "severity": rule["severity"],
                "advice": rule["advice"],
            })
    hits.sort(key=lambda x: (x["start"], -x["severity"]))
    return hits


def ai_flavor_score(text: str, lang: str = "auto") -> dict[str, Any]:
    """用 ndarray 特征加权计算 0-100 模板味分数（越高越假大空）。"""
    lg = detect_lang(text, lang)
    t = text or ""
    chars = max(1, len(re.sub(r"\s+", "", t)))
    sentences = split_sentences(t, lg)
    lengths = _sentence_lengths(sentences, lg)
    hits = scan_patterns(t, lg)

    # 1) 套路词密度
    per_100 = len(hits) / max(1.0, chars / 100.0)
    pattern_score = float(np.clip(per_100 * 12.0, 0.0, 40.0))
    # 2) 严重命中加权
    sev = np.asarray([int(h["severity"]) for h in hits], dtype=np.float32)
    severity_score = float(np.clip(sev.sum() * 2.2, 0.0, 20.0)) if sev.size else 0.0
    # 3) 句长过于均匀/过长
    if lengths.size >= 2:
        mean = float(lengths.mean())
        std = float(lengths.std())
        cv = std / (mean + 1e-6)
        uniform = float(np.clip((0.38 - cv) / 0.38, 0.0, 1.0))
        long_ratio = float((lengths > (42 if lg == "zh" else 24)).mean())
        rhythm_score = float(np.clip(uniform * 14.0 + long_ratio * 10.0, 0.0, 20.0))
    else:
        cv, uniform, long_ratio, rhythm_score = 0.0, 0.0, 0.0, 0.0
    # 4) 路标词密度
    trans_re = r"(首先|其次|再次|最后|与此同时|此外|然而|因此|综上所述|总而言之|值得注意的是)" if lg == "zh" else \
        r"\b(furthermore|moreover|additionally|in conclusion|in summary|firstly|secondly|finally)\b"
    trans = len(re.findall(trans_re, t, flags=re.I))
    trans_density = trans / max(1, len(sentences))
    trans_score = float(np.clip(trans_density * 16.0, 0.0, 16.0))
    # 5) 感叹号/问号/破折号堆叠与 emoji
    emoji = len(re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", t))
    punct = len(re.findall(r"[!！]{2,}|—{2,}|\.{3,}", t))
    style_score = float(np.clip((emoji + punct) * 2.5, 0.0, 4.0))

    dims = {
        "pattern_density": round(pattern_score, 2),
        "severity": round(severity_score, 2),
        "rhythm_uniformity": round(rhythm_score, 2),
        "transition_density": round(trans_score, 2),
        "punctuation_emoji": round(style_score, 2),
    }
    total = float(np.clip(sum(dims.values()), 0.0, 100.0))
    level = "natural" if total < 25 else ("borderline" if total < 50 else "template")
    return {
        "ok": True, "lang": lg, "score": round(total, 1), "level": level,
        "dimensions": dims, "hits": hits, "hit_count": len(hits),
        "sentences": len(sentences), "chars": len(t),
        "sentence_cv": round(cv, 3), "long_sentence_ratio": round(long_ratio, 3),
        "advice": [h["advice"] for h in hits[:5]],
    }


# --------------------------------------------------------------------------- 保守改写
def _apply_word_map(masked: str, mapping: Iterable[tuple[str, str]], lang: str) -> tuple[str, list[dict]]:
    out = masked
    changes: list[dict] = []
    for old, new in mapping:
        if not old:
            continue
        if lang == "en":
            pat = re.compile(r"(?<![A-Za-z])" + re.escape(old) + r"(?![A-Za-z])", re.IGNORECASE)
        else:
            pat = re.compile(re.escape(old))
        cnt = len(pat.findall(out))
        if not cnt:
            continue
        out = pat.sub(new, out)
        changes.append({"from": old, "to": new, "count": cnt, "kind": "phrase"})
    return out, changes


def _clean_spacing(text: str, lang: str) -> str:
    t = re.sub(r"[ \t]{2,}", " ", text)
    t = re.sub(r"[ \t]+([,.;:!?，。；：！？])", r"\1", t)
    t = re.sub(r"([，。；：！？])\1+", r"\1", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    if lang == "en":
        t = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t.strip()


def _preserved_report(before: str, after: str) -> dict[str, Any]:
    b = Counter(x[2] for x in _protected_spans(before))
    a = Counter(x[2] for x in _protected_spans(after))
    missing = list((b - a).elements())
    return {"ok": not missing, "count": sum(b.values()), "missing": missing[:10]}


def rewrite_natural(text: str, lang: str = "auto", *, preserve_terms: Optional[list[str]] = None,
                    aggressive: bool = False) -> dict[str, Any]:
    """保守去模板味改写：只替换固定套话/重复路标，默认不动语义连接词与事实。"""
    lg = detect_lang(text, lang)
    original = text or ""
    masked, protected = _mask_protected(original)
    # 用户指定术语也保护
    extra: list[str] = []
    for term in sorted({str(x) for x in (preserve_terms or []) if str(x)}, key=len, reverse=True):
        if term in masked:
            extra.append(term)
            masked = masked.replace(term, f"\ue100{len(extra) - 1}\ue101")
    mapping = list(_ZH_REPLACEMENTS if lg == "zh" else _EN_REPLACEMENTS)
    if not aggressive:
        # 保守模式只替换明确套话，不动“不仅/而且/不是/而是”这类可能承载语义的搭配
        skip = {"不仅", "而且", "不是", "而是", "然而，", "因此，", "此外，", "首先，", "其次，", "最后，",
                "furthermore", "moreover", "additionally", "also", "firstly", "secondly", "finally"}
        mapping = [(a, b) for a, b in mapping if a not in skip]
    rewritten, changes = _apply_word_map(masked, mapping, lg)
    rewritten = _clean_spacing(rewritten, lg)
    for i, term in enumerate(extra):
        rewritten = rewritten.replace(f"\ue100{i}\ue101", term)
    rewritten = _unmask(rewritten, protected)
    rewritten = _clean_spacing(rewritten, lg)
    preserved = _preserved_report(original, rewritten)
    before_score = ai_flavor_score(original, lg)["score"]
    after_score = ai_flavor_score(rewritten, lg)["score"]
    return {
        "ok": True, "lang": lg, "original": original, "text": rewritten,
        "changed": rewritten != original, "changes": changes,
        "preserved": preserved, "score_before": before_score, "score_after": after_score,
        "note": "保守改写，只替换可解释的套话替换项；默认不改变事实、数字、引用、公式与链接。",
    }


def plain_language(text: str, lang: str = "auto", *, preserve_terms: Optional[list[str]] = None) -> dict[str, Any]:
    """把生硬书面/官样表达改得口语、直白，同时附带可核对的逐项改动清单。"""
    lg = detect_lang(text, lang)
    base = rewrite_natural(text, lg, preserve_terms=preserve_terms, aggressive=True)
    t = base["text"]
    changes = list(base["changes"])
    if lg == "zh":
        # 仅拆分超长复句，保留原意；用破折号/分号处断句
        parts = []
        for s in split_sentences(t, "zh"):
            if len(s) > 68:
                new = re.sub(r"([，；])(?=[^，；]{18,})", lambda m: "。" if m.group(1) == "；" else "，", s, count=1)
                if new != s:
                    changes.append({"from": s[:35] + "…", "to": new[:35] + "…", "count": 1, "kind": "sentence_split"})
                parts.append(new)
            else:
                parts.append(s)
        t = "".join(parts) if re.search(r"[。！？]$", t) else "。".join(parts)
        t = t.replace("。", "。") if t else t
    else:
        t = re.sub(r"\b(?:very|really|quite|actually|basically|essentially)\s+", "", t, flags=re.I)
    t = _clean_spacing(t, lg)
    preserved = _preserved_report(text or "", t)
    changes.append({"from": f"score {base['score_before']}", "to": f"score {base['score_after']}",
                    "count": 1, "kind": "score"})
    return {
        "ok": True, "lang": lg, "text": t, "original": text or "",
        "changed": t != (text or ""), "changes": changes, "preserved": preserved,
        "score_before": base["score_before"], "score_after": ai_flavor_score(t, lg)["score"],
    }


def polish_academic(text: str, lang: str = "auto") -> dict[str, Any]:
    """学术文体润色：去掉口语/夸张套话，保留术语、数字、引用、公式与不确定性表述。"""
    lg = detect_lang(text, lang)
    original = text or ""
    # 学术保护：LaTeX、引用、数字、单位、缩写、百分比
    masked, protected = _mask_protected(original)
    if lg == "zh":
        mapping = [
            ("非常", "较为"), ("很多", "较多"), ("特别", "尤其"), ("搞清楚", "厘清"),
            ("说白了", "简言之"), ("好处", "优势"), ("坏处", "局限"), ("厉害", "显著"),
            ("肯定", "可能"), ("一定是", "可能是"), ("众所周知，", ""), ("毫无疑问，", ""),
            ("显而易见，", ""), ("非常大的", "较大的"), ("大大", "显著"),
        ]
    else:
        mapping = [
            ("a lot of", "considerable"), ("lots of", "several"), ("really", ""), ("very", ""),
            ("huge", "substantial"), ("big", "large"), ("get", "obtain"), ("show", "demonstrate"),
            ("prove", "indicate"), ("delve into", "examine"), ("pivotal", "central"),
            ("meticulous", "careful"), ("seamlessly", "consistently"), ("robust", "reliable"),
        ]
    out, changes = _apply_word_map(masked, mapping, lg)
    out = _clean_spacing(out, lg)
    out = _unmask(out, protected)
    out = _clean_spacing(out, lg)
    preserved = _preserved_report(original, out)
    return {
        "ok": True, "lang": lg, "text": out, "original": original, "changes": changes,
        "preserved": preserved, "score_before": ai_flavor_score(original, lg)["score"],
        "score_after": ai_flavor_score(out, lg)["score"],
        "note": "仅做保守学术用词替换；引用、公式、数值与表格标记保持原样。",
    }


# --------------------------------------------------------------------------- 文风蒸馏
def _content_ngrams(text: str, lang: str, n: int = 2, top_k: int = 12) -> list[str]:
    if lang == "zh":
        # 把连续汉字切成 2-4 字候选短语，再按频次取 top
        grams: Counter = Counter()
        for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
            for k in (2, 3, 4):
                for i in range(len(chunk) - k + 1):
                    g = chunk[i:i + k]
                    if any(ch in _STOP_ZH for ch in g):
                        continue
                    grams[g] += 1
        items = [(g, c) for g, c in grams.most_common(top_k * 4) if c >= 2][:top_k]
        return [g for g, _ in items]
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", text.lower())
    grams = Counter()
    for i in range(len(words) - n + 1):
        g = " ".join(words[i:i + n])
        if any(w in _STOP_EN for w in words[i:i + n]):
            continue
        grams[g] += 1
    return [g for g, c in grams.most_common(top_k) if c >= 2]


def distill_style_profile(reference_texts: str | Iterable[str], *, name: str = "custom",
                          lang: str = "auto") -> dict[str, Any]:
    """从一/多篇参考文本提取可复用的文风画像（句长、标点、语气、常用短语）。"""
    texts = [reference_texts] if isinstance(reference_texts, str) else [str(x) for x in reference_texts]
    joined = "\n\n".join(t for t in texts if t.strip())
    if not joined.strip():
        raise ValueError("参考文本为空，无法提取文风")
    lg = detect_lang(joined, lang)
    sentences = split_sentences(joined, lg)
    lengths = _sentence_lengths(sentences, lg)
    chars = max(1, len(re.sub(r"\s+", "", joined)))
    sents = max(1, len(sentences))
    short_ratio = float((lengths <= (12 if lg == "zh" else 8)).mean()) if lengths.size else 0.0
    long_ratio = float((lengths >= (35 if lg == "zh" else 22)).mean()) if lengths.size else 0.0
    first_person = len(re.findall(r"我|我们|咱们|\b(?:I|we|my|our)\b", joined, flags=re.I))
    question = len(re.findall(r"[?？]", joined))
    exclaim = len(re.findall(r"[!！]", joined))
    ellipsis = len(re.findall(r"…|\.\.\.", joined))
    dash = len(re.findall(r"—|--", joined))
    comma = len(re.findall(r"[，,]", joined))
    colloquial = len(re.findall(r"哈|啦|嘛|呗|其实|说白了|老实说|kind of|really|honestly|you know|pretty much", joined, re.I))
    jargon = len(re.findall(r"赋能|抓手|闭环|生态|范式|底层逻辑|leverage|synergy|paradigm|holistic|robust", joined, re.I))
    metrics = {
        "sentences": sents, "chars": len(joined), "avg_sentence_len": round(float(lengths.mean()), 2) if lengths.size else 0.0,
        "sentence_len_std": round(float(lengths.std()), 2) if lengths.size else 0.0,
        "short_sentence_ratio": round(short_ratio, 3), "long_sentence_ratio": round(long_ratio, 3),
        "first_person_per_100": round(first_person * 100 / max(1.0, chars / 100.0), 2),
        "question_ratio": round(question / sents, 3), "exclaim_ratio": round(exclaim / sents, 3),
        "ellipsis_ratio": round(ellipsis / sents, 3), "dash_ratio": round(dash / sents, 3),
        "comma_per_sentence": round(comma / sents, 2),
        "colloquial_per_100": round(colloquial * 100 / max(1.0, chars / 100.0), 2),
        "jargon_per_100": round(jargon * 100 / max(1.0, chars / 100.0), 2),
    }
    # 语气向量：[正式, 口语, 直接, 温和, 热情, 克制]
    vec = np.asarray([
        max(0.0, 1.0 - metrics["colloquial_per_100"] / 2.0),
        min(1.0, metrics["colloquial_per_100"] / 2.0),
        min(1.0, 0.5 + metrics["short_sentence_ratio"]),
        min(1.0, 0.4 + (first_person / max(1.0, sents)) * 2.0),
        min(1.0, 0.3 + metrics["exclaim_ratio"] * 2.0 + metrics["ellipsis_ratio"]),
        max(0.0, 1.0 - metrics["exclaim_ratio"] - metrics["jargon_per_100"] / 3.0),
    ], dtype=np.float32)
    vec = vec / float(np.linalg.norm(vec) + 1e-6)
    tone_labels = ["formal", "casual", "direct", "warm", "lively", "restrained"]
    tone = {k: round(float(v), 3) for k, v in zip(tone_labels, vec)}
    top_phrases = _content_ngrams(joined, lg, top_k=10)
    prompt_block = (
        f"文风要求：语言为{'中文' if lg == 'zh' else '英文'}；平均句长约 {metrics['avg_sentence_len']} 个"
        f"{'字' if lg == 'zh' else '词'}，短句占比 {metrics['short_sentence_ratio']:.0%}；"
        f"逗号/句约 {metrics['comma_per_sentence']}；"
        f"口语词密度 {metrics['colloquial_per_100']}/100 字，黑话密度 {metrics['jargon_per_100']}/100 字。"
        f"常用表达参考（仅在合适时自然使用）：{'、'.join(top_phrases[:6]) or '无'}。"
        "保持与参考文本相近的句长节奏与用词习惯，不要堆砌固定路标词。"
    )
    return {
        "ok": True, "version": VERSION, "name": name, "lang": lg, "metrics": metrics,
        "tone_vector": [round(float(x), 6) for x in vec], "tone": tone,
        "top_phrases": top_phrases, "prompt_block": prompt_block, "sources": len(texts),
    }


def style_audit(text: str, profile: dict[str, Any], lang: str = "auto") -> dict[str, Any]:
    """把待写文本与文风画像比对，给出相似度、差距与可执行修改建议。"""
    current = distill_style_profile(text, name="current", lang=lang or profile.get("lang", "auto"))
    a = np.asarray(profile.get("tone_vector") or [], dtype=np.float32)
    b = np.asarray(current.get("tone_vector") or [], dtype=np.float32)
    if a.size and a.size == b.size:
        sim = float(np.clip(np.dot(a, b), 0.0, 1.0))
    else:
        sim = 0.0
    pm, cm = profile.get("metrics") or {}, current.get("metrics") or {}
    keys = ["avg_sentence_len", "short_sentence_ratio", "long_sentence_ratio", "question_ratio",
            "ellipsis_ratio", "comma_per_sentence", "colloquial_per_100", "jargon_per_100"]
    diffs = {k: round(float(cm.get(k, 0.0)) - float(pm.get(k, 0.0)), 3) for k in keys}
    suggestions: list[str] = []
    if abs(diffs["avg_sentence_len"]) > max(3.0, 0.2 * float(pm.get("avg_sentence_len") or 1)):
        suggestions.append("平均句长偏离参考文风：多写短句，再穿插一个稍长的解释句。")
    if diffs["colloquial_per_100"] < -0.5:
        suggestions.append("表达偏书面：可增加自然口语词，但别堆语气词。")
    if diffs["jargon_per_100"] > 0.5:
        suggestions.append("抽象词/黑话偏多：换成具体动作与对象。")
    if diffs["question_ratio"] < -0.08:
        suggestions.append("参考文本常用设问推进，可补一处真问题而非反问套话。")
    if not suggestions:
        suggestions.append("整体节奏接近参考文风，重点检查事实、数字与引用是否保持。")
    return {"ok": True, "similarity": round(sim, 3), "diffs": diffs,
            "current_metrics": cm, "suggestions": suggestions,
            "content_score": ai_flavor_score(text, current["lang"])["score"]}


# --------------------------------------------------------------------------- 生成前 / 流程
def enhance_prompt(prompt: str, *, audience: str = "", tone: str = "", language: str = "auto",
                   must_keep: Optional[list[str]] = None) -> dict[str, Any]:
    """在生成前补充可执行约束，从源头减少模板化输出。"""
    original = (prompt or "").strip()
    lg = detect_lang(original, language)
    constraints = [
        "先给结论或具体事实，再补原因；不要用时代背景/定义开场。",
        "句长有变化：短句为主，长句只在解释因果关系时出现。",
        "用具体名词和动词，少用空泛形容词；删除不能提供新信息的句子。",
        "不要机械使用“首先/其次/最后”“综上所述”等路标词，靠内容推进。",
        "不要为了工整硬凑三点式排比或对仗句。",
        "结尾给可验证结果、下一步或边界条件，不写空泛愿景。",
    ]
    if audience:
        constraints.append(f"读者画像：{audience}；信息密度和例子按此调整。")
    if tone:
        constraints.append(f"语气：{tone}；保持全篇一致，不要突然切换口吻。")
    if must_keep:
        constraints.append("必须原样保留：" + "；".join(str(x) for x in must_keep))
    constraints.append("事实、数字、日期、引用、公式、链接与专有名词不得改写或编造。")
    checklist = [
        "开头是否直接？", "是否每段都有新信息？", "是否出现套话/黑话？",
        "句长是否有快慢变化？", "事实/数字/引用是否原样保留？", "结尾是否避免空泛口号？",
    ]
    enhanced = (
        f"【任务】{original}\n"
        f"【语言】{'中文' if lg == 'zh' else '英文'}\n"
        "【硬约束】\n" + "\n".join(f"- {c}" for c in constraints) + "\n"
        "【自检】写完后逐条核对，未通过先改写再输出：\n" + "\n".join(f"- {x}" for x in checklist)
    )
    return {"ok": True, "original": original, "enhanced": enhanced, "language": lg,
            "constraints": constraints, "checklist": checklist}


def writing_workflow(topic: str, *, audience: str = "", fmt: str = "article", target_chars: int = 1200,
                     sources: Optional[list[str]] = None) -> dict[str, Any]:
    """轻量多角色写作流程（规划→草稿提示→审稿→修订提示），本地确定性、不伪造正文。"""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("topic 不能为空")
    keywords = _content_ngrams(topic, detect_lang(topic), top_k=4) or [topic[:16]]
    sections = [
        {"name": "引入", "purpose": "用一个具体场景/冲突/数字切入，提出核心问题。", "chars": int(target_chars * 0.15)},
        {"name": "拆解", "purpose": f"解释 {keywords[0]} 的现状与关键变量，给证据或例子。", "chars": int(target_chars * 0.3)},
        {"name": "反例/边界", "purpose": "指出什么时候不成立，避免单边论证。", "chars": int(target_chars * 0.25)},
        {"name": "结论/行动", "purpose": "给出可执行结论、下一步或判断标准。", "chars": int(target_chars * 0.3)},
    ]
    base_prompt = (
        f"写一篇{fmt}，主题：{topic}；目标读者：{audience or '普通中文读者'}；"
        f"篇幅约 {int(target_chars)} 字；结构：{'、'.join(s['name'] for s in sections)}。"
    )
    enhanced = enhance_prompt(base_prompt, audience=audience, tone="直接、具体、有人说话感",
                              must_keep=sources or [])
    stages = [
        {"role": "planner", "goal": "确定论点、读者与边界", "output": "一页提纲",
         "prompt": f"列 3 个可验证论点与 2 个反例；主题：{topic}；读者：{audience or '普通读者'}"},
        {"role": "drafter", "goal": "按提纲写出完整初稿", "output": "初稿", "prompt": enhanced["enhanced"],
         "sections": sections},
        {"role": "critic", "goal": "按清单挑问题，不改写", "output": "问题清单",
         "prompt": "逐段检查：套话、句长单调、无证据断言、数字/引用错误、空洞结尾；每条给出定位与改法。"},
        {"role": "reviser", "goal": "按问题清单修订并保留事实", "output": "终稿",
         "prompt": "只修 critics 指出的问题；保护数字、引用、公式、专有名词；输出终稿与修改说明。"},
    ]
    return {"ok": True, "topic": topic, "audience": audience, "format": fmt,
            "target_chars": int(target_chars), "keywords": keywords, "outline": sections,
            "enhanced_prompt": enhanced["enhanced"], "checklist": enhanced["checklist"],
            "stages": stages, "sources": list(sources or []),
            "note": "本函数只产出流程与提示，不代替生成器伪造正文。"}


def run_writing_workflow(topic: str, generator: Optional[Callable[[str, dict], str]] = None, *,
                         audience: str = "", fmt: str = "article", target_chars: int = 1200,
                         sources: Optional[list[str]] = None) -> dict[str, Any]:
    """执行写作流程；``generator`` 必须是调用方提供的可调用对象，缺失时返回计划。"""
    wf = writing_workflow(topic, audience=audience, fmt=fmt, target_chars=target_chars, sources=sources)
    if generator is None:
        wf["executed"] = False
        return wf
    context: dict[str, Any] = {"topic": topic, "outline": wf["outline"]}
    outputs: list[dict[str, Any]] = []
    for st in wf["stages"]:
        text = str(generator(st["prompt"], dict(context)) or "")
        outputs.append({"role": st["role"], "output": text})
        context[st["role"]] = text
    final = outputs[-1]["output"] if outputs else ""
    wf.update({"executed": True, "outputs": outputs, "final": final,
               "final_audit": ai_flavor_score(final) if final else None})
    return wf


def status() -> dict[str, Any]:
    return {
        "ok": True, "version": VERSION, "module": "amika_ng.selfmodel.humanize_toolbox",
        "zh_rules": len(_ZH_RULES), "en_rules": len(_EN_RULES),
        "zh_replacements": len(_ZH_REPLACEMENTS), "en_replacements": len(_EN_REPLACEMENTS),
        "capabilities": ["scan", "score", "rewrite", "plain", "academic", "style_distill",
                         "style_audit", "prompt_enhance", "writing_workflow"],
    }