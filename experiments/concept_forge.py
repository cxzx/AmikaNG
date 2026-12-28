# -*- coding: utf-8 -*-
"""龙女概念融合造词工坊（T246）。

把两个不同领域的概念融合为新的表达概念：生成新术语、语义定义、
应用场景、原创例句，并做规则化一致性打分与冲突拒绝。

公共接口：
    forge_concepts(concept_a, concept_b, constraints=None) -> list[dict]

constraints 支持字段（均可省略）：
    max_terms  (int, 默认 5)   最多返回的术语数
    min_score  (float, 默认 0.5) 低于该分的候选直接丢弃
    forbidden  (list[str], 默认 []) 术语中含任一子串即拒绝

设计边界（首版）：不训练模型、不联网、不调第三方服务；
全部逻辑为规则化 + 种子化随机，同一输入输出完全一致。

用法：
    python experiments/concept_forge.py --demo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from typing import Any, Dict, List, Optional

__all__ = ["forge_concepts"]

_TRAITS = ("韧性", "流动感", "直觉", "秩序感", "温度", "锋利", "包容", "生长性")
_DOMAINS = ("叙事设定", "界面文案", "世界观构筑", "产品命名", "角色塑造")
_EXAMPLES = (
    "这个设定最迷人的地方，正是那份挥之不去的{term}。",
    "她开口的瞬间，整个空间都浸在一种{term}的氛围里。",
    "与其解释规则，不如让读者自己触摸那点{term}。",
)


def _normalize(text: Any) -> str:
    return "".join(ch for ch in str(text).strip().lower() if not ch.isspace())


def _units(concept: str) -> List[str]:
    return [ch for ch in concept if ch.strip()]


def _seed_of(a: str, b: str) -> int:
    raw = _normalize(a) + "|" + _normalize(b)
    return int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12], 16)


def _blend_pool(u_a: List[str], u_b: List[str], a: str, b: str) -> List[str]:
    ha = max(1, len(u_a) // 2)
    hb = max(1, len(u_b) // 2)
    pool = [
        "".join(u_a[:ha] + u_b[hb:]),
        "".join(u_b[:hb] + u_a[ha:]),
        "".join(u_a[:ha] + u_b[:hb]),
        "".join(u_a[-ha:] + u_b[-hb:]),
        a + b,
        b + a,
    ]
    seen, out = set(), []
    for term in pool:
        term = term.strip()
        if term and term not in seen and term != a and term != b:
            seen.add(term)
            out.append(term)
    return out


def _score(term: str, a: str, b: str) -> float:
    score = 0.55
    if 2 <= len(term) <= 5:
        score += 0.2
    overlap = len(set(term) & (set(a) | set(b)))
    score += min(0.15, 0.03 * overlap)
    if len(set(term)) == len(term):
        score += 0.05
    return round(min(1.0, score), 2)


def forge_concepts(
    concept_a: str,
    concept_b: str,
    constraints: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """融合两个概念，返回确定性的候选术语列表（含定义/场景/例句/评分）。"""
    a, b = str(concept_a).strip(), str(concept_b).strip()
    if not a or not b:
        raise ValueError("concept_a / concept_b 不能为空")
    if _normalize(a) == _normalize(b):
        raise ValueError("冲突拒绝：两个概念语义相同，无法融合")

    cons = dict(constraints or {})
    forbidden = [str(w) for w in cons.get("forbidden", []) if str(w)]
    max_terms = max(0, int(cons.get("max_terms", 5)))
    min_score = float(cons.get("min_score", 0.5))

    seed = _seed_of(a, b)
    rng = random.Random(seed)
    u_a, u_b = _units(a), _units(b)

    results: List[Dict[str, Any]] = []
    for term in _blend_pool(u_a, u_b, a, b):
        if any(w in term for w in forbidden):
            continue
        score = _score(term, a, b)
        if score < min_score:
            continue
        ta, tb = rng.sample(_TRAITS, 2)
        domain = rng.choice(_DOMAINS)
        example = rng.choice(_EXAMPLES).format(term=term)
        results.append(
            {
                "term": term,
                "definition": (
                    "融合「{a}」与「{b}」产生的原创概念：以{ta}为骨、{tb}为韵，"
                    "描述二者交叠处的独特性质。"
                ).format(a=a, b=b, ta=ta, tb=tb),
                "scenario": (
                    "适用于{domain}：当需要同时唤起「{a}」与「{b}」的联想时，"
                    "用「{term}」承载这层混合语义。"
                ).format(domain=domain, a=a, b=b, term=term),
                "example": example,
                "score": score,
                "seed": seed,
            }
        )
        if len(results) >= max_terms:
            break

    results.sort(key=lambda item: (-item["score"], item["term"]))
    return results[:max_terms]


def _demo() -> None:
    pairs = [("龙女", "星轨"), ("龙女", "潮汐"), ("龙女", "机械")]
    for a, b in pairs:
        print(json.dumps({"pair": [a, b], "results": forge_concepts(a, b)},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="龙女概念融合造词工坊")
    parser.add_argument("--demo", action="store_true", help="运行内置演示")
    args = parser.parse_args()
    if args.demo:
        _demo()
    else:
        parser.print_help()
