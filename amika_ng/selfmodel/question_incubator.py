"""龙女自主疑问孵化引擎（T247）。

最小实现边界：只新增本模块，不修改任何已有记忆检索、训练或能力路由代码。
可独立运行：`python -m amika_ng.selfmodel.question_incubator` 或直接 `python question_incubator.py`。

核心能力：
- KnowledgeGap：记录"我不确定/不知道"的知识缺口（带主题、置信度、证据）。
- QuestionCandidate：由一个或多个缺口孵化出的候选疑问（带问题文本、探索计划、成熟度）。
- QuestionIncubator：从缺口出发，孵化候选疑问，按成熟度/新颖度打分排序，
  产出可执行的探索计划（exploration plan），并做去重与合并。

设计为纯标准库、无外部依赖、无模型权重，可注入时钟以便测试确定性。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterable, List, Optional


# ---------------------------------------------------------------------------
# 轻量数据结构
# ---------------------------------------------------------------------------


@dataclass
class KnowledgeGap:
    """一个知识缺口：模型意识到自己不知道/不确定的东西。"""

    topic: str
    uncertainty: float = 0.5  # 0~1，越高越不确定
    evidence: str = ""  # 触发该缺口的观察/提问/日志
    source: str = "unknown"  # 来源：user / memory / reflection / ...
    gap_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self.topic = (self.topic or "").strip()
        if not self.topic:
            raise ValueError("KnowledgeGap.topic 不能为空")
        # 夹紧到 [0, 1]
        self.uncertainty = max(0.0, min(1.0, float(self.uncertainty)))


@dataclass
class QuestionCandidate:
    """由缺口孵化出的候选疑问。"""

    question: str
    gap_ids: List[str] = field(default_factory=list)
    exploration_plan: List[str] = field(default_factory=list)
    maturity: float = 0.0  # 0~1，孵化成熟度
    novelty: float = 0.0  # 0~1，与已有疑问的差异度
    score: float = 0.0  # 综合排序分
    candidate_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self.question = (self.question or "").strip()
        if not self.question:
            raise ValueError("QuestionCandidate.question 不能为空")


# ---------------------------------------------------------------------------
# 孵化引擎
# ---------------------------------------------------------------------------


class QuestionIncubator:
    """自主疑问孵化引擎。

    用法：
        inc = QuestionIncubator()
        inc.observe(KnowledgeGap(topic="龙女音色在强噪声下的稳定性", uncertainty=0.8, evidence="..."))
        cands = inc.incubate(min_score=0.3)
        for c in cands:
            print(c.question, c.score, c.exploration_plan)
    """

    # 把缺口的不确定度映射为疑问成熟度的权重
    _MATURITY_WEIGHT = 0.6
    _NOVELTY_WEIGHT = 0.4

    def __init__(
        self,
        clock: Optional[Callable[[], float]] = None,
        ngram_size: int = 3,
    ) -> None:
        self._clock = clock or time.time
        self._ngram_size = max(1, int(ngram_size))
        self._gaps: List[KnowledgeGap] = []
        self._candidates: List[QuestionCandidate] = []
        self._seen_ngrams: set[str] = set()

    # -- 输入 ---------------------------------------------------------------

    def observe(self, gap: KnowledgeGap) -> KnowledgeGap:
        """登记一个知识缺口；同主题的旧缺口会被更高不确定度的新缺口替换。"""
        for i, g in enumerate(self._gaps):
            if g.topic == gap.topic:
                # 同主题：保留不确定度更高的那条（视为更强烈的认知缺口）
                if gap.uncertainty >= g.uncertainty:
                    self._gaps[i] = gap
                return self._gaps[i]
        self._gaps.append(gap)
        return gap

    def observe_many(self, gaps: Iterable[KnowledgeGap]) -> List[KnowledgeGap]:
        return [self.observe(g) for g in gaps]

    # -- 孵化 ---------------------------------------------------------------

    def _make_question(self, gap: KnowledgeGap) -> QuestionCandidate:
        """从单个缺口孵化出候选疑问 + 探索计划。"""
        q = f"关于「{gap.topic}」，我目前不确定（uncertainty={gap.uncertainty:.2f}），"
        q += "真相究竟是什么？我该用什么证据来确认？"
        plan = [
            f"检索内部记忆与语料中与「{gap.topic}」相关的条目",
            f"检查已有结论的置信度与证据链（触发证据：{gap.evidence or '无'}）",
            f"若仍不确定，设计一次最小验证（查询/实验/追问用户）",
            "把验证结果写回知识缺口，更新不确定性",
        ]
        return QuestionCandidate(
            question=q,
            gap_ids=[gap.gap_id],
            exploration_plan=plan,
            maturity=round(min(1.0, gap.uncertainty * 0.9), 4),
            novelty=0.0,
        )

    def _ngrams(self, text: str) -> set[str]:
        t = "".join(ch for ch in text if not ch.isspace())
        if len(t) < self._ngram_size:
            return {t} if t else set()
        return {t[i : i + self._ngram_size] for i in range(len(t) - self._ngram_size + 1)}

    def _compute_novelty(self, candidate: QuestionCandidate) -> float:
        """与已产出的候选疑问做 n-gram 重叠，重叠越低越新颖。"""
        grams = self._ngrams(candidate.question)
        if not grams or not self._seen_ngrams:
            return 1.0
        overlap = len(grams & self._seen_ngrams) / max(1, len(grams))
        return round(max(0.0, 1.0 - overlap), 4)

    def _score(self, candidate: QuestionCandidate) -> float:
        s = (
            self._MATURITY_WEIGHT * candidate.maturity
            + self._NOVELTY_WEIGHT * candidate.novelty
        )
        return round(max(0.0, min(1.0, s)), 4)

    def incubate(
        self,
        *,
        min_score: float = 0.0,
        limit: Optional[int] = None,
        drop_duplicates: bool = True,
    ) -> List[QuestionCandidate]:
        """从当前所有知识缺口孵化候选疑问，按综合分降序返回。"""
        produced: List[QuestionCandidate] = []
        for gap in self._gaps:
            cand = self._make_question(gap)
            cand.novelty = self._compute_novelty(cand)
            cand.score = self._score(cand)
            if cand.score < min_score:
                continue
            produced.append(cand)

        # 去重：优先保留综合分最高的
        produced.sort(key=lambda c: (-c.score, -c.maturity, c.question))
        if drop_duplicates:
            deduped: List[QuestionCandidate] = []
            for c in produced:
                if c.novelty >= 0.999 and self._seen_ngrams:
                    # 与已有疑问几乎无重叠才视为新疑问；否则跳过
                    continue
                deduped.append(c)
                self._seen_ngrams |= self._ngrams(c.question)
            produced = deduped

        if limit is not None:
            produced = produced[: max(0, int(limit))]

        # 记录本轮产出的疑问，供后续新颖度比较
        for c in produced:
            self._seen_ngrams |= self._ngrams(c.question)
        self._candidates.extend(produced)
        return produced

    # -- 序列化 -------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "gaps": [asdict(g) for g in self._gaps],
            "candidates": [asdict(c) for c in self._candidates],
            "meta": {
                "count_gaps": len(self._gaps),
                "count_candidates": len(self._candidates),
                "ngram_size": self._ngram_size,
            },
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def stats(self) -> dict:
        return {
            "gaps": len(self._gaps),
            "candidates": len(self._candidates),
            "avg_uncertainty": round(
                sum(g.uncertainty for g in self._gaps) / len(self._gaps), 4
            )
            if self._gaps
            else 0.0,
        }


# ---------------------------------------------------------------------------
# 独立运行演示
# ---------------------------------------------------------------------------


def _demo() -> None:
    inc = QuestionIncubator()
    inc.observe_many(
        [
            KnowledgeGap(
                topic="龙女音色在强噪声下的稳定性",
                uncertainty=0.82,
                evidence="用户在农机强光尘土场景下反馈听不清",
                source="user",
            ),
            KnowledgeGap(
                topic="东方青龙在暗光座舱里的辨识度",
                uncertainty=0.68,
                evidence="车内夜间截图对比度不足",
                source="reflection",
            ),
            KnowledgeGap(
                topic="龙女音色在强噪声下的稳定性",
                uncertainty=0.9,  # 同主题更高不确定度，替换旧缺口
                evidence="白露语音回归报告复现",
                source="test",
            ),
        ]
    )
    cands = inc.incubate(min_score=0.2)
    print(inc.to_json())
    print("stats:", inc.stats())
    print("top:", cands[0].question if cands else "无")


if __name__ == "__main__":
    _demo()
