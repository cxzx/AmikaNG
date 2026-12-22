"""回复/ASR 质量门纯函数（clean-room 自研，无第三方依赖）。

从 superbody 抽离（架构审查 ADR-002）：把与编排无关的文本质量判定集中为纯函数模块，
便于单测、复用与替换；superbody 保留 re-export 以兼容既有调用与测试 mock 接缝。
全部统计仅使用本仓库自采语料，不引用任何第三方源码或外部模型。
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from typing import Optional


def _degenerate_text(t: str) -> bool:
    """判定文本是否退化（空/过短/纯符号/单字符重复），用于 ASR 与回复质量门。"""
    s = str(t or "").strip()
    if len(s) < 2:
        return True
    core = re.sub(r"[\W_]+", "", s, flags=re.UNICODE)
    if len(core) < 2:
        return True
    if len(set(core)) == 1:
        return True
    return False


def _asr_text_usable(text: str, lang: Optional[str]) -> bool:
    """ASR 结果可用性门：非退化，且满足其一——≥2 汉字 / ≥2 词 / 纯西里尔（俄语）。

    用于拦截原型 ASR 的乱码（如单个假名、无空格拉丁串、多文字家族混排）。
    明确请求中文时要求 ≥2 汉字且不含西里尔；汉字与西里尔混排、或 ≥3 种文字家族
    （汉/西里尔/拉丁/谚文/假名）混排一律判乱码。
    """
    if _degenerate_text(text):
        return False
    s = str(text)
    han = len(re.findall(r"[\u4e00-\u9fff]", s))
    cyr = len(re.findall(r"[а-яА-ЯёЁ]", s))
    latin = len(re.findall(r"[a-zA-Z]", s))
    hangul = len(re.findall(r"[\uac00-\ud7af]", s))
    kana = len(re.findall(r"[\u3040-\u30ff]", s))
    families = sum(1 for n in (han, cyr, latin, hangul, kana) if n > 0)
    if families >= 3:
        return False
    if han and cyr:
        return False
    if str(lang or "").lower().startswith("zh"):
        return han >= 2 and cyr == 0
    if han >= 2:
        return True
    if len(s.split()) >= 2:
        return True
    if cyr and cyr >= latin:
        return True
    return False


# ---------------------------------------------------------------- 回复通顺度门（自研字级二元组统计）
_HAN_RUN = re.compile(r"[\u4e00-\u9fff]+")
_CYRILLIC = re.compile(r"[а-яА-ЯёЁ]")
_FLUENCY_CACHE: dict = {}
DEFAULT_FLUENCY_CORPUS = (
    "data/supermodel/web_corpus/web_pairs.jsonl",
    "data/supermodel/conversations.jsonl",
)


def _load_fluency_model(paths) -> Optional[tuple[dict, dict]]:
    """从自研语料（jsonl 文本字段）统计汉字字级 unigram/bigram 频次，进程内缓存。

    仅使用本仓库自采语料，不引用任何第三方源码或外部模型。
    """
    key = tuple(str(p) for p in paths)
    if key in _FLUENCY_CACHE:
        return _FLUENCY_CACHE[key]
    bi: Counter = Counter()
    uni: Counter = Counter()
    for p in paths:
        try:
            with open(p, encoding="utf-8") as fh:
                for ln in fh:
                    try:
                        o = json.loads(ln)
                    except Exception:
                        continue
                    vals = o.values() if isinstance(o, dict) else (o if isinstance(o, list) else ())
                    for v in vals:
                        if isinstance(v, str):
                            for run in _HAN_RUN.findall(v):
                                uni.update(run)
                                bi.update(a + b for a, b in zip(run, run[1:]))
        except OSError:
            continue
    model = (dict(bi), dict(uni)) if bi else None
    _FLUENCY_CACHE[key] = model
    return model


def _fluency_score(text: str, model: Optional[tuple[dict, dict]]) -> Optional[float]:
    """平滑字级二元组平均对数概率（add-0.5，V=6000）；汉字二元组 <3 时不判（None）。"""
    if not model:
        return None
    bi, uni = model
    bs = [a + b for run in _HAN_RUN.findall(str(text or "")) for a, b in zip(run, run[1:])]
    if len(bs) < 3:
        return None
    alpha, vocab = 0.5, 6000
    return sum(math.log((bi.get(b, 0) + alpha) / (uni.get(b[0], 0) + alpha * vocab)) for b in bs) / len(bs)


def _bigram_coverage(text: str, model: Optional[tuple[dict, dict]]) -> Optional[float]:
    """汉字相邻二元组在自研语料中的出现比例；二元组 <3 时不判（None）。"""
    if not model:
        return None
    bi = model[0]
    bs = [a + b for run in _HAN_RUN.findall(str(text or "")) for a, b in zip(run, run[1:])]
    if len(bs) < 3:
        return None
    return sum(b in bi for b in bs) / len(bs)