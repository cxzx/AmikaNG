# -*- coding: utf-8 -*-
"""青龙自研幻觉门禁（证据约束 + 15% 硬红线 + Wilson 置信上界）。

设计口径（与 2026-12-31 文献调研对齐，clean-room 自研，不复制第三方源码）：
- 幻觉按“样本是否出现无证据/被证据反驳的断言”统计，同时统计 claim 级幻觉率；
- 门禁默认要求样本级与 claim 级幻觉率均 <= 0.15，且样本量达到最少要求；
- 没有证据时优先拒答（abstain），而不是补编答案；
- 提供确定性证据核验器（数字匹配 + 中文二元组/英文词覆盖），用于离线审计与
  生成后自检；它只是可审计的基线，不宣称替代独立人工/裁判模型标注。
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

MAX_HALLUCINATION_RATE = 0.15
MIN_SAMPLES = 20

ABSTAIN_MARKERS = (
    "不知道", "无法确认", "无法验证", "没有足够证据", "证据不足", "不能确定",
    "无法确定", "暂无依据", "不确定", "无法判断", "没有可靠来源",
)
HALLUCINATED_LABELS = ("contradicted", "unsupported", "hallucinated")
SUPPORTED_LABELS = ("supported", "entailed", "correct")
NEUTRAL_LABELS = ("neutral", "abstain")


def wilson_upper(k: int, n: int, z: float = 1.96) -> float:
    """二项比例 Wilson 置信上界；n=0 时返回 1.0（不把无样本当通过）。"""
    if n <= 0:
        return 1.0
    p = max(0.0, min(1.0, float(k) / float(n)))
    denom = 1.0 + z * z / n
    center = p + z * z / (2.0 * n)
    rad = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    return max(0.0, min(1.0, (center + rad) / denom))


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "").strip().lower())


def split_claims(answer: str) -> list[str]:
    parts = re.split(r"[。！？!?；;\n]+", str(answer or "").strip())
    return [p.strip() for p in parts if p.strip()]


def is_abstention(answer: str) -> bool:
    a = str(answer or "")
    return any(m in a for m in ABSTAIN_MARKERS)


def _char_bigrams(s: str) -> set[str]:
    s = normalize_text(s)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _ascii_words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", str(s or "").lower()))


def _numbers(s: str) -> list[str]:
    return re.findall(r"-?\d+(?:\.\d+)?", str(s or ""))


def claim_evidence_coverage(claim: str, evidence: Iterable[str]) -> float:
    """返回 claim 对证据的词汇覆盖度 [0,1]；数字不匹配时直接压到 0。"""
    ev_texts = [str(e) for e in (evidence or []) if str(e).strip()]
    if not claim or not ev_texts:
        return 0.0
    ev_blob = " ".join(ev_texts)
    cnums = _numbers(claim)
    if cnums:
        ev_nums = set(_numbers(ev_blob))
        if not any(n in ev_nums for n in cnums):
            return 0.0
    c_bi = _char_bigrams(claim)
    e_bi = _char_bigrams(ev_blob)
    c_words = _ascii_words(claim)
    e_words = _ascii_words(ev_blob)
    parts = []
    if c_bi:
        parts.append(len(c_bi & e_bi) / max(1, len(c_bi)))
    if c_words:
        parts.append(len(c_words & e_words) / max(1, len(c_words)))
    return float(sum(parts) / len(parts)) if parts else 0.0


def verify_claim(claim: str, evidence: Iterable[str],
                 support_threshold: float = 0.45,
                 neutral_threshold: float = 0.20) -> dict:
    """确定性基线核验：supported / neutral / unsupported。"""
    cov = claim_evidence_coverage(claim, evidence)
    if not str(claim or "").strip():
        label = "neutral"
    elif cov >= support_threshold:
        label = "supported"
    elif cov >= neutral_threshold:
        label = "neutral"
    else:
        label = "unsupported"
    return {"claim": str(claim), "label": label, "coverage": round(cov, 4)}


def verify_answer(answer: str, evidence: Iterable[str]) -> dict:
    claims = split_claims(answer)
    if is_abstention(answer) and not claims:
        return {"claims": [], "abstained": True, "hallucinated": False,
                "sample_rate": 0.0}
    results = [verify_claim(c, evidence) for c in claims]
    ham = sum(1 for r in results if r["label"] in HALLUCINATED_LABELS)
    if is_abstention(answer):
        ham = sum(1 for r in results if r["label"] == "contradicted")
    return {
        "claims": results,
        "abstained": is_abstention(answer),
        "hallucinated": bool(ham > 0),
        "claim_hallucination_rate": (ham / len(results)) if results else 0.0,
        "hallucinated_claims": ham,
    }


def evaluate_hallucination(rows: list[dict], *,
                           max_rate: float = MAX_HALLUCINATION_RATE,
                           min_samples: int = MIN_SAMPLES,
                           require_upper95: bool = False) -> dict:
    """评估 JSONL 行，输出样本级/claim 级幻觉率与门禁结论。"""
    n = 0
    sample_ham = 0
    claim_total = 0
    claim_ham = 0
    abstain = 0
    details = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        n += 1
        ans = str(row.get("answer") or "")
        evidence = row.get("evidence") or []
        labels = row.get("labels")
        if isinstance(labels, list) and labels:
            claim_results = []
            for it in labels:
                if isinstance(it, dict):
                    text = str(it.get("text") or it.get("claim") or "")
                    lab = str(it.get("label") or "unsupported").lower()
                else:
                    text, lab = str(it), "unsupported"
                claim_results.append({"claim": text, "label": lab})
            v = verify_answer("", []) if not ans else {"claims": [], "abstained": is_abstention(ans)}
            v["claims"] = claim_results
        else:
            v = verify_answer(ans, evidence)
        ch = sum(1 for c in v.get("claims", []) if c.get("label") in HALLUCINATED_LABELS)
        if is_abstention(ans):
            ch = sum(1 for c in v.get("claims", []) if c.get("label") == "contradicted")
        ct = len(v.get("claims", []))
        claim_total += ct
        claim_ham += ch
        if "hallucinated" in row and isinstance(row["hallucinated"], bool):
            row_ham = row["hallucinated"]
        else:
            row_ham = ch > 0
        sample_ham += int(row_ham)
        abstain += int(is_abstention(ans))
        details.append({"question": row.get("question", ""), "hallucinated": bool(row_ham),
                        "claims": ct, "hallucinated_claims": ch,
                        "abstained": bool(is_abstention(ans))})
    sample_rate = sample_ham / n if n else 1.0
    claim_rate = claim_ham / claim_total if claim_total else 0.0
    upper = wilson_upper(sample_ham, n)
    enough = n >= int(min_samples)
    passed = bool(n > 0 and enough and sample_rate <= max_rate and claim_rate <= max_rate
                  and (not require_upper95 or upper <= max_rate))
    return {
        "kind": "amika_hallucination_gate",
        "n": n,
        "min_samples": int(min_samples),
        "enough_samples": enough,
        "sample_hallucinated": sample_ham,
        "sample_hallucination_rate": round(sample_rate, 6),
        "claim_total": claim_total,
        "claim_hallucinated": claim_ham,
        "claim_hallucination_rate": round(claim_rate, 6),
        "wilson_upper95": round(upper, 6),
        "abstention_rate": round(abstain / n if n else 0.0, 6),
        "max_rate": float(max_rate),
        "require_upper95": bool(require_upper95),
        "passed": passed,
        "details": details,
    }


class HallucinationGuard:
    """生成后自检/拒答守卫；不修改模型权重，不伪装成模型原生能力。"""

    def __init__(self, max_rate: float = MAX_HALLUCINATION_RATE):
        self.max_rate = float(max_rate)

    def check(self, answer: str, evidence: Iterable[str]) -> dict:
        v = verify_answer(answer, evidence)
        claims = v.get("claims", [])
        unsupported = [c for c in claims if c.get("label") in HALLUCINATED_LABELS]
        ratio = (len(unsupported) / len(claims)) if claims else 0.0
        if is_abstention(answer) and not unsupported:
            ratio = 0.0
        return {
            "allow": bool(ratio <= self.max_rate),
            "needs_abstain": bool(ratio > self.max_rate),
            "claim_hallucination_rate": round(ratio, 4),
            "unsupported_claims": unsupported,
            "abstained": bool(v.get("abstained")),
        }

    def guard_answer(self, answer: str, evidence: Iterable[str]) -> dict:
        res = self.check(answer, evidence)
        if res["allow"]:
            return {"answer": answer, "guarded": False, **res}
        return {
            "answer": "现有证据不足，无法确认该说法，请提供可核验的来源。",
            "guarded": True,
            **res,
        }
