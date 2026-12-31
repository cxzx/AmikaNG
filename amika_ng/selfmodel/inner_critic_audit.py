"""内评者 / 评估器版本快照与动作排序审计（clean-room 自研，纯标准库）。

方法来源（只借鉴公开思想，不复制第三方源码或数据）：
  https://www.brainintelli.com/research.html

定位：
- 给“受限自主生命周期 / 自我创新 / 成长账本”提供一个可审计的评估器变更记录；
- 每次评估器修订都保存版本、准则权重、来源说明与摘要；
- 用同一批候选动作对比修订前后的排序变化（首位动作、Kendall tau、位移），
  并检查预算是否对齐；
- 输出始终标记 advisory_only=True、online_autonomy_granted=False。

边界：
- 本模块是工程评估与审计机制，不声称意识、主观情绪或生物机制；
- 不授予线上自主决策权，也不修改任何线上模型或训练流程。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

AUTHORITY: dict[str, Any] = {
    "advisory_only": True,
    "online_autonomy_granted": False,
    "note": "评估器快照与排序审计仅用于可审计原型，不授予线上自主决策权。",
}
VALID_DIRECTIONS = ("maximize", "minimize")


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class CriterionSpec:
    name: str
    weight: float
    direction: str = "maximize"
    scale: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("criterion.name 必须是非空字符串")
        if not _is_finite_number(self.weight) or float(self.weight) <= 0.0:
            raise ValueError(f"criterion.weight 必须是有限正数: {self.name}")
        if self.direction not in VALID_DIRECTIONS:
            raise ValueError(f"criterion.direction 必须是 {VALID_DIRECTIONS}: {self.name}")
        if not _is_finite_number(self.scale) or float(self.scale) <= 0.0:
            raise ValueError(f"criterion.scale 必须是有限正数: {self.name}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "weight": float(self.weight),
            "direction": self.direction,
            "scale": float(self.scale),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CriterionSpec":
        if not isinstance(data, Mapping):
            raise ValueError("criterion 必须是映射")
        return cls(
            name=str(data.get("name", "")),
            weight=data.get("weight"),
            direction=str(data.get("direction", "maximize")),
            scale=data.get("scale", 1.0),
        )


@dataclass(frozen=True)
class EvaluatorSnapshot:
    version: str
    created_at: str
    rationale: str
    criteria: tuple[CriterionSpec, ...]
    parent_version: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("snapshot.version 必须是非空字符串")
        if not isinstance(self.created_at, str) or not self.created_at.strip():
            raise ValueError("snapshot.created_at 必须是非空字符串")
        if not isinstance(self.rationale, str) or not self.rationale.strip():
            raise ValueError("snapshot.rationale 必须是非空字符串")
        if not isinstance(self.criteria, tuple) or not self.criteria:
            raise ValueError("snapshot.criteria 至少需要 1 个准则")
        names = [c.name for c in self.criteria]
        if len(set(names)) != len(names):
            raise ValueError("snapshot.criteria 存在重复准则名")
        if self.parent_version is not None and (
            not isinstance(self.parent_version, str) or not self.parent_version.strip()
        ):
            raise ValueError("snapshot.parent_version 必须是非空字符串或 None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "rationale": self.rationale,
            "criteria": [c.to_dict() for c in self.criteria],
            "parent_version": self.parent_version,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EvaluatorSnapshot":
        if not isinstance(data, Mapping):
            raise ValueError("snapshot 必须是映射")
        raw_criteria = data.get("criteria")
        if not isinstance(raw_criteria, (list, tuple)) or not raw_criteria:
            raise ValueError("snapshot.criteria 必须是非空列表")
        return cls(
            version=str(data.get("version", "")),
            created_at=str(data.get("created_at", "")),
            rationale=str(data.get("rationale", "")),
            criteria=tuple(CriterionSpec.from_dict(item) for item in raw_criteria),
            parent_version=data.get("parent_version"),
        )

    def digest(self) -> str:
        return hashlib.sha256(_canonical_json(self.to_dict()).encode("utf-8")).hexdigest()

    def evaluate(self, candidate_metrics: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
        if not isinstance(candidate_metrics, Mapping):
            raise ValueError("candidate_metrics 必须是映射")
        scores: dict[str, float] = {}
        for action, metrics in candidate_metrics.items():
            if not isinstance(action, str) or not action.strip():
                raise ValueError("候选动作 id 必须是非空字符串")
            if not isinstance(metrics, Mapping):
                raise ValueError(f"候选动作 {action} 的指标必须是映射")
            total = 0.0
            for criterion in self.criteria:
                value = metrics.get(criterion.name)
                if not _is_finite_number(value):
                    raise ValueError(
                        f"候选动作 {action} 缺少或非有限指标: {criterion.name}"
                    )
                sign = 1.0 if criterion.direction == "maximize" else -1.0
                total += (
                    float(criterion.weight)
                    * sign
                    * (float(value) / float(criterion.scale))
                )
            scores[action] = float(total)
        return scores

    def rank_actions(self, candidate_metrics: Mapping[str, Mapping[str, Any]]) -> list[str]:
        scores = self.evaluate(candidate_metrics)
        return sorted(scores, key=lambda action: (-scores[action], action))

    def rank_with_scores(
        self, candidate_metrics: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any]:
        scores = self.evaluate(candidate_metrics)
        ranking = sorted(scores, key=lambda action: (-scores[action], action))
        return {
            "version": self.version,
            "snapshot_digest": self.digest(),
            "scores": scores,
            "ranking": ranking,
        }


def make_snapshot(
    criteria: Sequence[CriterionSpec | Mapping[str, Any]],
    *,
    version: str,
    rationale: str,
    created_at: Optional[str] = None,
    parent_version: Optional[str] = None,
) -> EvaluatorSnapshot:
    specs = tuple(
        item if isinstance(item, CriterionSpec) else CriterionSpec.from_dict(item)
        for item in criteria
    )
    return EvaluatorSnapshot(
        version=version,
        created_at=created_at or _now_iso(),
        rationale=rationale,
        criteria=specs,
        parent_version=parent_version,
    )


def _criterion_diff(
    before: EvaluatorSnapshot, after: EvaluatorSnapshot
) -> dict[str, Any]:
    before_map = {c.name: c for c in before.criteria}
    after_map = {c.name: c for c in after.criteria}
    added = [after_map[name].to_dict() for name in sorted(set(after_map) - set(before_map))]
    removed = [before_map[name].to_dict() for name in sorted(set(before_map) - set(after_map))]
    changed: dict[str, dict[str, Any]] = {}
    for name in sorted(set(before_map) & set(after_map)):
        if before_map[name].to_dict() != after_map[name].to_dict():
            changed[name] = {
                "before": before_map[name].to_dict(),
                "after": after_map[name].to_dict(),
            }
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "changed_flag": bool(added or removed or changed),
    }


def _budget_diff(
    budget_before: Any,
    budget_after: Any,
    *,
    tolerance: float,
) -> dict[str, Any]:
    if budget_before is None and budget_after is None:
        return {"checked": False, "matched": None, "diff": {}}
    if budget_before is None or budget_after is None:
        return {
            "checked": False,
            "matched": None,
            "diff": {},
            "missing_side": "before" if budget_before is None else "after",
        }
    if not isinstance(budget_before, Mapping) or not isinstance(budget_after, Mapping):
        raise ValueError("budget_before / budget_after 必须是映射")
    keys = sorted(set(budget_before) | set(budget_after))
    diffs: dict[str, float] = {}
    missing: list[str] = []
    for key in keys:
        if key not in budget_before or key not in budget_after:
            missing.append(key)
            continue
        left = budget_before[key]
        right = budget_after[key]
        if not _is_finite_number(left) or not _is_finite_number(right):
            raise ValueError(f"budget 字段 {key} 必须是有限数值")
        diffs[key] = float(left) - float(right)
    matched = not missing and all(abs(v) <= tolerance for v in diffs.values())
    out: dict[str, Any] = {"checked": True, "matched": bool(matched), "diff": diffs}
    if missing:
        out["missing_keys"] = missing
    return out


def _as_snapshot(value: EvaluatorSnapshot | Mapping[str, Any]) -> EvaluatorSnapshot:
    if isinstance(value, EvaluatorSnapshot):
        return value
    return EvaluatorSnapshot.from_dict(value)


def audit_evaluator_change(
    before: EvaluatorSnapshot | Mapping[str, Any],
    after: EvaluatorSnapshot | Mapping[str, Any],
    candidate_metrics: Mapping[str, Mapping[str, Any]],
    *,
    budget_before: Optional[Mapping[str, Any]] = None,
    budget_after: Optional[Mapping[str, Any]] = None,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    """对比两个评估器快照在同一批候选动作上的排序变化并生成审计记录。"""
    before_snap = _as_snapshot(before)
    after_snap = _as_snapshot(after)
    if not _is_finite_number(tolerance) or float(tolerance) < 0.0:
        raise ValueError("tolerance 必须是非负有限数")
    if not isinstance(candidate_metrics, Mapping) or not candidate_metrics:
        raise ValueError("candidate_metrics 至少需要 1 个候选动作")

    actions = list(candidate_metrics.keys())
    before_eval = before_snap.rank_with_scores(candidate_metrics)
    after_eval = after_snap.rank_with_scores(candidate_metrics)
    ranking_before = before_eval["ranking"]
    ranking_after = after_eval["ranking"]

    pos_before = {action: idx for idx, action in enumerate(ranking_before)}
    pos_after = {action: idx for idx, action in enumerate(ranking_after)}
    displacements = {
        action: pos_after[action] - pos_before[action] for action in actions
    }
    rank_displacement = sum(abs(delta) for delta in displacements.values())
    max_displacement = max(abs(delta) for delta in displacements.values())

    pairs = list(itertools.combinations(actions, 2))
    reordered_pairs = 0
    for left, right in pairs:
        before_order = pos_before[left] < pos_before[right]
        after_order = pos_after[left] < pos_after[right]
        if before_order != after_order:
            reordered_pairs += 1
    if len(pairs) >= 1:
        concordant = len(pairs) - reordered_pairs
        kendall_tau: Optional[float] = (
            (concordant - reordered_pairs) / float(len(pairs))
        )
    else:
        kendall_tau = None

    decision_changed = ranking_before[0] != ranking_after[0]
    criteria_diff = _criterion_diff(before_snap, after_snap)
    criteria_changed = bool(criteria_diff.pop("changed_flag"))

    issues: list[str] = []
    warnings: list[str] = []
    before_digest = before_snap.digest()
    after_digest = after_snap.digest()
    if before_snap.version == after_snap.version and before_digest != after_digest:
        issues.append("same_version_different_content: 版本号相同但快照内容不同")
    if after_snap.version != before_snap.version:
        if after_snap.parent_version is None:
            warnings.append("lineage_parent_missing: 修订快照未填写 parent_version")
        elif after_snap.parent_version != before_snap.version:
            warnings.append(
                "lineage_parent_mismatch: after.parent_version 与 before.version 不一致"
            )

    budget = _budget_diff(budget_before, budget_after, tolerance=float(tolerance))
    if budget.get("missing_side"):
        warnings.append(f"budget_missing_one_side: {budget['missing_side']}")
    if budget["matched"] is False:
        warnings.append("budget_mismatch: 修订前后预算未对齐")

    if issues:
        status = "invalid"
    elif decision_changed:
        status = "top_action_changed"
    elif reordered_pairs > 0:
        status = "ranking_changed"
    elif criteria_changed:
        status = "criteria_changed_ranking_stable"
    else:
        status = "unchanged"

    score_deltas = {
        action: float(after_eval["scores"][action] - before_eval["scores"][action])
        for action in actions
    }
    record: dict[str, Any] = {
        "kind": "inner_critic_evaluator_audit",
        "audit_version": 1,
        "recorded_at": _now_iso(),
        "before_version": before_snap.version,
        "after_version": after_snap.version,
        "before_digest": before_digest,
        "after_digest": after_digest,
        "before_snapshot": before_snap.to_dict(),
        "after_snapshot": after_snap.to_dict(),
        "criteria_changed": criteria_changed,
        "criterion_diff": criteria_diff,
        "decision_changed": bool(decision_changed),
        "top_action_before": ranking_before[0],
        "top_action_after": ranking_after[0],
        "ranking_before": ranking_before,
        "ranking_after": ranking_after,
        "scores_before": before_eval["scores"],
        "scores_after": after_eval["scores"],
        "score_deltas": score_deltas,
        "rank_displacement": int(rank_displacement),
        "max_displacement": int(max_displacement),
        "rank_changes": displacements,
        "reordered_pairs": int(reordered_pairs),
        "total_pairs": int(len(pairs)),
        "kendall_tau": kendall_tau,
        "budget": budget,
        "budget_matched": budget["matched"],
        "issues": issues,
        "warnings": warnings,
        "status": status,
        "authority": dict(AUTHORITY),
    }
    digest_payload = {
        key: value for key, value in record.items() if key != "recorded_at"
    }
    record["audit_digest"] = hashlib.sha256(
        _canonical_json(digest_payload).encode("utf-8")
    ).hexdigest()
    return record


def append_audit_to_ledger(path: str | Path, record: Mapping[str, Any]) -> dict[str, Any]:
    """把审计记录追加到成长账本 JSONL；拒绝任何授予线上自主权的记录。"""
    if not isinstance(record, Mapping):
        raise ValueError("record 必须是映射")
    if record.get("kind") != "inner_critic_evaluator_audit":
        raise ValueError("record.kind 必须是 inner_critic_evaluator_audit")
    authority = record.get("authority")
    if not isinstance(authority, Mapping):
        raise ValueError("record 缺少 authority 字段")
    if authority.get("online_autonomy_granted") is not False:
        raise ValueError("拒绝写入：记录未明确 online_autonomy_granted=False")
    if authority.get("advisory_only") is not True:
        raise ValueError("拒绝写入：记录未明确 advisory_only=True")

    entry = dict(record)
    entry.setdefault("ledger_entry_type", "inner_critic_audit")
    entry.setdefault("appended_at", _now_iso())
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(_canonical_json(entry) + "\n")
    return entry


def read_audit_ledger(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    entries: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        if isinstance(item, dict):
            entries.append(item)
    return entries
