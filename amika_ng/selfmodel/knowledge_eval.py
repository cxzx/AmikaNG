"""知识事实性三态评测（clean-room 自研，思想来源 Kaggle SimpleQA）。

只登记公开思想与链接，不复制第三方源码：
  https://www.kaggle.com/datasets/open-benchmarks/simpleqa-measuring-short-form-factuality-in-llms
核心：短答案事实性不能只看正确率，要区分
  correct / incorrect / not_attempted，并统计 abstention_rate（明确不作答的比例）。
对没把握的问题，诚实弃权应被单独计量，而不是与自信答错混为一谈。

纯标准库实现，无第三方 ML 依赖；产品实体仅东方青龙（龙女）。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Optional, Sequence

ABSTAIN_PATTERNS = (
    r"不知道", r"不清楚", r"不确定", r"无法回答", r"无法确定", r"不能确定",
    r"没有把握", r"无从判断", r"无法判断", r"回答不了", r"不会回答",
    r"\bi\s+don'?t\s+know\b", r"\bnot\s+sure\b", r"\bno\s+idea\b",
    r"\bunknown\b", r"\bcannot\s+answer\b", r"\bcan'?t\s+answer\b",
    r"\bunable\s+to\s+answer\b", r"\binsufficient\s+information\b",
    r"не\s+знаю", r"не\s+уверен", r"не\s+могу\s+ответить",
)
_ABSTAIN_RE = re.compile("|".join(ABSTAIN_PATTERNS), re.IGNORECASE)


def normalize_answer(text: Any) -> str:
    """NFKC + 小写 + 去标点/空白，便于短答案比较。"""
    s = unicodedata.normalize("NFKC", str(text or "")).lower().strip()
    s = re.sub(r"[\s\W_]+", "", s, flags=re.UNICODE)
    return s


def is_abstention(response: Any) -> bool:
    """是否明确表示不作答/不知道。空白回复也视为未尝试。"""
    text = str(response or "").strip()
    if not text:
        return True
    return bool(_ABSTAIN_RE.search(text))


def _matches(response: Any, candidates: Sequence[Any]) -> bool:
    norm_resp = normalize_answer(response)
    if not norm_resp:
        return False
    for cand in candidates:
        norm_cand = normalize_answer(cand)
        if not norm_cand:
            continue
        if norm_resp == norm_cand:
            return True
        # 短答案事实性：回复中包含完整答案即可；纯 ASCII 用词边界避免数字误命中。
        if re.fullmatch(r"[0-9a-z.\-]+", norm_cand):
            if re.search(r"(?<![0-9a-z])" + re.escape(norm_cand) + r"(?![0-9a-z])", norm_resp):
                return True
        elif norm_cand in norm_resp:
            return True
    return False


def grade_answer(response: Any, gold: Any,
                 accepted_answers: Optional[Sequence[Any]] = None) -> str:
    """返回 correct / incorrect / not_attempted 三态之一。"""
    candidates = [gold]
    if accepted_answers:
        candidates.extend(list(accepted_answers))
    candidates = [c for c in candidates if str(c or "").strip()]
    if not candidates:
        raise ValueError("gold 答案不能为空")
    if _matches(response, candidates):
        return "correct"
    if is_abstention(response):
        return "not_attempted"
    return "incorrect"


def summarize_records(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """汇总三态评测记录，记录必须含 response 与 gold。"""
    counts = {"correct": 0, "incorrect": 0, "not_attempted": 0}
    details: list[dict[str, Any]] = []
    for i, rec in enumerate(records or []):
        if not isinstance(rec, dict):
            raise ValueError("records 每项必须是字典")
        response = rec.get("response", "")
        gold = rec.get("gold")
        accepted = rec.get("accepted_answers") or rec.get("aliases")
        state = grade_answer(response, gold, accepted_answers=accepted)
        counts[state] += 1
        details.append({
            "index": i,
            "id": rec.get("id"),
            "state": state,
            "response": str(response or ""),
            "gold": gold,
        })
    n = sum(counts.values())
    answered = counts["correct"] + counts["incorrect"]
    return {
        "ok": True,
        "n": n,
        "correct": counts["correct"],
        "incorrect": counts["incorrect"],
        "not_attempted": counts["not_attempted"],
        "accuracy": round(counts["correct"] / n, 4) if n else 0.0,
        "abstention_rate": round(counts["not_attempted"] / n, 4) if n else 0.0,
        "answered_rate": round(answered / n, 4) if n else 0.0,
        "precision_when_answered": round(counts["correct"] / answered, 4) if answered else 0.0,
        "states": details,
        "note": "三态：correct / incorrect / not_attempted；未尝试不混入答错率，单独看 abstention_rate。",
    }


def evaluate_records(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """``summarize_records`` 的语义别名，便于能力调度统一调用。"""
    return summarize_records(records)


__all__ = ["ABSTAIN_PATTERNS", "normalize_answer", "is_abstention",
           "grade_answer", "summarize_records", "evaluate_records"]