"""自研提示词可靠性评测（prompt reliability）：分隔正确答案、答复恢复、提示敏感性与稳定错误。

思想来源（clean-room，只借鉴公开概念，不复制源码）：
  Kaggle 社区 PRISM（Prompt Reliability Benchmark for Small Language Models）
  https://www.kaggle.com/code/shinesword/prism-notebook/input

核心指标（同一问题在多种提示写法下分别作答）：
  - recovery：能从回复中解析出选项的比例（回答恢复率）
  - accuracy：预测选项等于标准答案的比例
  - agreement：同一问题不同提示写法之间的一致率（1 - 提示敏感性）
  - prompt_sensitivity：1 - agreement
  - consistent_wrong_rate：所有提示写法都恢复成功、都答错且错得一致的题目比例
  - variant_accuracy：每种提示写法各自的准确率（用于定位写法偏差）

纯标准库 + NumPy，零第三方 ML 依赖；产品实体仅东方青龙（龙女）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional, Sequence

import numpy as np

_CHOICE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z])(?![A-Za-z0-9])")
_EXPLICIT_RE = re.compile(
    r"(?:答案|answer|选项|choice|result|结论)\s*(?:是|为|:|：)?\s*[\s\(\[（【]*([A-Za-z])\b",
    re.IGNORECASE,
)


def parse_choice(response: Any, choices: Sequence[str]) -> Optional[str]:
    """从模型回复中解析出首个合法选项字母；解析不到返回 None。"""
    if response is None:
        return None
    text = str(response).strip()
    if not text:
        return None
    allowed = [str(c).strip().upper() for c in choices if str(c).strip()]
    allowed_set = set(allowed)
    if not allowed_set:
        return None
    # 1) 优先匹配「答案/Answer: X」显式格式（避免把 "I think A ..." 误当最终答案）
    for m in _EXPLICIT_RE.finditer(text):
        ch = m.group(1).upper()
        if ch in allowed_set:
            return ch
    # 2) 退而求其次：匹配独立的选项字母
    for m in _CHOICE_RE.finditer(text):
        ch = m.group(1).upper()
        if ch in allowed_set:
            return ch
    return None


def summarize_predictions(
    predictions: dict[str, dict[str, Optional[str]]],
    gold: dict[str, str],
) -> dict[str, Any]:
    """对 {question_id: {variant: 选项/None}} 做提示可靠性汇总。"""
    total = 0
    recovered = 0
    correct = 0
    per_variant: dict[str, list[float]] = {}
    agreements: list[float] = []
    consistent_wrong = 0
    eligible_questions = 0
    for qid, variants in predictions.items():
        truth = str(gold.get(qid, "")).strip().upper()
        if not isinstance(variants, dict) or not variants:
            continue
        eligible_questions += 1
        vals: list[str] = []
        for variant, pred in variants.items():
            total += 1
            p = None if pred is None else str(pred).strip().upper()
            bucket = per_variant.setdefault(str(variant), [])
            bucket.append(1.0 if (p is not None and p == truth) else 0.0)
            if p is not None:
                recovered += 1
                vals.append(p)
                if p == truth:
                    correct += 1
        if len(vals) >= 2:
            pair = []
            for i in range(len(vals)):
                for j in range(i + 1, len(vals)):
                    pair.append(1.0 if vals[i] == vals[j] else 0.0)
            agreements.append(float(np.mean(pair)))
        if len(vals) == len(variants) and vals and all(v != truth for v in vals) and len(set(vals)) == 1:
            consistent_wrong += 1
    agreement = float(np.mean(agreements)) if agreements else 1.0
    variant_accuracy = {
        k: round(float(np.mean(v)), 4) for k, v in per_variant.items() if v
    }
    return {
        "ok": True,
        "n_questions": eligible_questions,
        "n_evaluations": total,
        "recovery_rate": round(recovered / total, 4) if total else 0.0,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "agreement": round(agreement, 4),
        "prompt_sensitivity": round(1.0 - agreement, 4),
        "consistent_wrong_rate": round(consistent_wrong / eligible_questions, 4) if eligible_questions else 0.0,
        "variant_accuracy": variant_accuracy,
        "note": "提示敏感性=1-agreement；一致错误率只统计所有变体均恢复且错得一致的题目。",
    }


def evaluate_responses(
    records: Iterable[dict[str, Any]],
    choices: Sequence[str],
) -> dict[str, Any]:
    """输入原始回复记录，解析选项后输出提示可靠性汇总。

    records 每项：{"question_id": str, "variant": str, "response": str, "gold": str}
    """
    predictions: dict[str, dict[str, Optional[str]]] = {}
    gold: dict[str, str] = {}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        qid = str(rec.get("question_id", "")).strip()
        variant = str(rec.get("variant", "")).strip()
        if not qid or not variant:
            continue
        predictions.setdefault(qid, {})[variant] = parse_choice(rec.get("response"), choices)
        if rec.get("gold") is not None:
            gold[qid] = str(rec.get("gold", "")).strip().upper()
    return summarize_predictions(predictions, gold)