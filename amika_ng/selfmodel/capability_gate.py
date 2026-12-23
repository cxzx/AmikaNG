# -*- coding: utf-8 -*-
"""能力级门禁：按能力逐项统计通过率，未达阈值的能力不允许写入成长账本。

设计原则
--------
1. **按能力聚合**：495 项知识评测（165 项 × 3 类任务）按 ``capability`` 分组，
   每项能力 3 题即 3 分制，避免"整体 92%"掩盖单项 0 分。
2. **门禁先于记账**：先算 ``gate_report``；只有 ``passed_gate=True`` 时才允许把
   ``knowledge`` 聚合分写入 ``GrowthLedger``，否则只产出审计报告。
3. **不伪造指标名**：``growth._normalize_metrics`` 只接受 6 个 competency key，
   因此账本里只写 ``knowledge``（= 达标能力占比），逐项细节留在报告里。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

DEFAULT_THRESHOLD = 1.0


def _records(eval_result: Mapping[str, Any]) -> list[dict]:
    kn = eval_result.get("knowledge") or {}
    recs = kn.get("records")
    if isinstance(recs, list):
        return [r for r in recs if isinstance(r, dict) and r.get("capability")]
    return []


def score_by_capability(eval_result: Mapping[str, Any]) -> dict[str, dict]:
    """把逐题记录聚合成 ``{能力名: {n, passed, accuracy, kinds, failures}}``。"""
    out: dict[str, dict] = {}
    for r in _records(eval_result):
        cap = str(r["capability"])
        slot = out.setdefault(cap, {"n": 0, "passed": 0, "kinds": {}, "failures": []})
        slot["n"] += 1
        ok = bool(r.get("passed"))
        slot["passed"] += int(ok)
        kind = str(r.get("kind") or "")
        k = slot["kinds"].setdefault(kind, {"n": 0, "passed": 0})
        k["n"] += 1
        k["passed"] += int(ok)
        if not ok:
            slot["failures"].append({
                "kind": kind,
                "expected": r.get("expected"),
                "response": str(r.get("response") or "")[:120],
            })
    for slot in out.values():
        slot["accuracy"] = round(slot["passed"] / slot["n"], 4) if slot["n"] else 0.0
    return out


def gate_report(eval_result: Mapping[str, Any], *, threshold: float = DEFAULT_THRESHOLD,
                expected_capabilities: Iterable[str] | None = None) -> dict:
    """生成能力级门禁报告；不写任何账本。"""
    scores = score_by_capability(eval_result)
    expected = sorted(set(expected_capabilities or ()))
    missing = [c for c in expected if c not in scores]
    evaluated = sorted(scores)
    passed = [c for c in evaluated if scores[c]["accuracy"] >= threshold]
    failed = [c for c in evaluated if scores[c]["accuracy"] < threshold]
    denom = len(expected) if expected else len(evaluated)
    coverage = round(len(passed) / denom, 4) if denom else 0.0
    kn = eval_result.get("knowledge") or {}
    return {
        "threshold": threshold,
        "overall_accuracy": kn.get("accuracy"),
        "evaluated_capabilities": len(evaluated),
        "expected_capabilities": denom,
        "missing_capabilities": missing,
        "passed_capabilities": len(passed),
        "failed_capabilities": len(failed),
        "coverage": coverage,
        "passed_gate": bool(denom) and not missing and not failed,
        "failed_detail": {c: scores[c]["failures"] for c in failed},
        "scores": scores,
    }


def gate_and_record(ledger: Any, eval_result: Mapping[str, Any], *, threshold: float = DEFAULT_THRESHOLD,
                   expected_capabilities: Iterable[str] | None = None,
                   notes: str = "", evaluation_matrix: Mapping[str, Any] | None = None,
                   task_names: Iterable[str] | None = None,
                   stage_steps: int = 0, force: bool = False) -> dict:
    """门禁 + 记账。未通过门禁且未 ``force`` 时**不写账本**，只返回报告。"""
    report = gate_report(eval_result, threshold=threshold, expected_capabilities=expected_capabilities)
    report["recorded"] = False
    if not report["passed_gate"] and not force:
        report["note"] = "未达能力级门禁阈值，未写入成长账本"
        return report
    ledger.record(
        {"knowledge": report["coverage"]},
        notes=notes or f"能力级门禁 {report['passed_capabilities']}/{report['expected_capabilities']}",
        evaluation_matrix=evaluation_matrix,
        task_names=task_names,
        stage_steps=stage_steps,
    )
    report["recorded"] = True
    report["note"] = f"已写入成长账本 knowledge={report['coverage']}"
    return report