"""T235 记忆冲突仲裁机制（实验版，白名单路径）。

只做一件事：给定两条同主题的记忆陈述，给出保留/替换/并存/待确认的裁决。
纯函数、无 IO、无副作用，便于在 experiments/ 下先验证语义，再决定是否升格进 amika_ng。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Decision(str, Enum):
    KEEP = "保留"
    REPLACE = "替换"
    COEXIST = "并存"
    CONFIRM = "待确认"


@dataclass(frozen=True)
class MemoryClaim:
    """一条记忆陈述的最小输入模型。

    text:        陈述正文（用于语义/主语比对）
    subject:     事实主语，如 "用户住址"
    value:       事实取值，如 "上海"
    updated_at:  最近一次确认时间戳（可比较的数值/字符串；None 表示未知）
    source:      来源，如 "user_explicit" / "inferred" / "legacy"
    confidence:  0..1，来源可信度
    """

    text: str
    subject: Optional[str] = None
    value: Optional[str] = None
    updated_at: Optional[float] = None
    source: str = "unknown"
    confidence: float = 0.5


@dataclass(frozen=True)
class ArbitrationResult:
    decision: Decision
    reason: str
    winner: Optional[MemoryClaim] = None


_EXPLICIT_SOURCES = {"user_explicit", "user_confirmed", "manual"}


def _same_value(a: MemoryClaim, b: MemoryClaim) -> bool:
    if a.value is not None and b.value is not None:
        return a.value.strip() == b.value.strip()
    return a.text.strip() == b.text.strip()


def arbitrate(old: MemoryClaim, new: MemoryClaim) -> ArbitrationResult:
    """对同一主语的旧/新两条记忆做裁决。

    规则优先级（从高到低）：
    1. 值完全相同 -> 保留（无冲突）。
    2. 明确时序更新：两边 updated_at 都有且不相等 -> 新者替换旧者。
    3. 来源可信度悬殊（显式来源 vs 推断来源）-> 显式来源胜出。
    4. 双方都非显式来源且时序不可比 -> 待确认，不自动覆盖。
    5. 同一时间戳但值不同 -> 并存，交给上层展示冲突。
    """
    if _same_value(old, new):
        return ArbitrationResult(Decision.KEEP, "值一致，无冲突", old)

    if old.updated_at is not None and new.updated_at is not None:
        if new.updated_at > old.updated_at:
            return ArbitrationResult(Decision.REPLACE, "新记忆时序更新，替换旧值", new)
        if old.updated_at > new.updated_at:
            return ArbitrationResult(Decision.KEEP, "旧记忆时序更新，保留旧值", old)
        return ArbitrationResult(Decision.COEXIST, "同一时间戳但取值不同，并存待人工确认", None)

    old_explicit = old.source in _EXPLICIT_SOURCES
    new_explicit = new.source in _EXPLICIT_SOURCES
    if old_explicit and not new_explicit:
        return ArbitrationResult(Decision.KEEP, "旧记忆来源更可信（显式），保留", old)
    if new_explicit and not old_explicit:
        return ArbitrationResult(Decision.REPLACE, "新记忆来源更可信（显式），替换", new)

    if old.confidence != new.confidence:
        if new.confidence > old.confidence:
            return ArbitrationResult(Decision.REPLACE, "新记忆置信度更高，替换", new)
        return ArbitrationResult(Decision.KEEP, "旧记忆置信度更高，保留", old)

    return ArbitrationResult(Decision.CONFIRM, "时序不可比且可信度相当，待用户确认", None)
