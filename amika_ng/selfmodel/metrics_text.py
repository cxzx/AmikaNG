"""自研文本相似度指标：BLEU 与词级 F1（不依赖 nltk / sacrebleu 等任何第三方库）。

方法来源：《多模态大模型：从理论到实践》12.3.1 提到多模态问答常用 Accuracy / F1 / BLEU / ROUGE
衡量输出与参考答案的一致程度。**只取指标定义，不采用书中代码**（书中用 nltk 现成函数）：
这里按 BLEU 的原始定义（1~4 gram 精度几何平均 × 简洁惩罚）与 F1 的原始定义自研实现。

中文没有空格分词，统一按"字符"切分（对短答案如"12""红色"更稳定），英文按空格切分后按字符处理
会失真，所以提供 `tokenize(mode)`。
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Sequence


def tokenize(text: str, mode: str = "char") -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if mode == "word":
        return [t for t in text.split() if t]
    return [ch for ch in text if not ch.isspace()]


def ngram_counts(tokens: Sequence[str], n: int) -> Counter:
    return Counter(tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1))


def bleu(reference: str, hypothesis: str, *, max_n: int = 4, mode: str = "char") -> float:
    """BLEU-N（默认 4）。

    对短答案（如"75"）做"有效阶数"处理：只统计分母非零的 n 阶，避免 2 字答案因缺 3/4-gram
    恒判 0 分（标准 BLEU 的已知短板，sacrebleu 用 effective_order 同样处理）。
    """
    ref = tokenize(reference, mode)
    hyp = tokenize(hypothesis, mode)
    if not hyp:
        return 0.0
    precisions = []
    for n in range(1, max_n + 1):
        rc = ngram_counts(ref, n)
        hc = ngram_counts(hyp, n)
        total = sum(hc.values())
        if total == 0:
            continue
        overlap = sum(min(c, rc.get(g, 0)) for g, c in hc.items())
        precisions.append(overlap / total)
    if not precisions or any(p <= 0 for p in precisions):
        return 0.0
    geo = math.exp(sum(math.log(p) for p in precisions) / len(precisions))
    bp = 1.0 if len(hyp) >= len(ref) else math.exp(1 - len(ref) / max(len(hyp), 1))
    return round(geo * bp, 4)


def token_f1(reference: str, hypothesis: str, *, mode: str = "char") -> float:
    ref = tokenize(reference, mode)
    hyp = tokenize(hypothesis, mode)
    if not ref or not hyp:
        return 0.0
    rc, hc = Counter(ref), Counter(hyp)
    overlap = sum(min(c, hc.get(t, 0)) for t, c in rc.items())
    if overlap == 0:
        return 0.0
    precision = overlap / len(hyp)
    recall = overlap / len(ref)
    return round(2 * precision * recall / (precision + recall), 4)


def exact_match(reference: str, hypothesis: str) -> float:
    return 1.0 if (reference or "").strip() == (hypothesis or "").strip() else 0.0


def corpus_bleu(pairs: Sequence[tuple[str, str]], *, max_n: int = 4, mode: str = "char") -> float:
    """把多个样本的 n-gram 统计累加后再算 BLEU（语料级，避免句子级零分淹没差异）。"""
    if not pairs:
        return 0.0
    match = [0] * max_n
    total = [0] * max_n
    hyp_len = ref_len = 0
    for ref, hyp in pairs:
        r, h = tokenize(ref, mode), tokenize(hyp, mode)
        hyp_len += len(h)
        ref_len += len(r)
        for n in range(1, max_n + 1):
            rc, hc = ngram_counts(r, n), ngram_counts(h, n)
            total[n - 1] += sum(hc.values())
            match[n - 1] += sum(min(c, rc.get(g, 0)) for g, c in hc.items())
    precisions = []
    for i in range(max_n):
        if total[i] == 0:
            continue
        precisions.append(match[i] / total[i])
    if not precisions or any(p <= 0 for p in precisions):
        return 0.0
    geo = math.exp(sum(math.log(p) for p in precisions) / len(precisions))
    bp = 1.0 if hyp_len >= ref_len else math.exp(1 - ref_len / max(hyp_len, 1))
    return round(geo * bp, 4)