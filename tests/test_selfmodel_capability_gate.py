# -*- coding: utf-8 -*-
"""能力级门禁测试：逐项聚合、未达标不记账、达标才写 knowledge。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.capability_gate import (  # noqa: E402
    gate_and_record, gate_report, score_by_capability,
)


def _res(rows):
    return {"ok": True, "knowledge": {"accuracy": sum(r["passed"] for r in rows) / len(rows),
                                      "records": rows}}


def _row(cap, kind, passed):
    return {"id": f"{cap}::{kind}", "capability": cap, "kind": kind,
            "passed": passed, "expected": cap, "response": cap if passed else "x"}


def test_score_by_capability_groups_three_kinds():
    rows = [_row("a.b", "name_from_desc", True), _row("a.b", "desc_from_name", False),
            _row("a.b", "category_from_name", True), _row("c.d", "name_from_desc", True)]
    scores = score_by_capability(_res(rows))
    assert scores["a.b"]["n"] == 3 and scores["a.b"]["passed"] == 2
    assert abs(scores["a.b"]["accuracy"] - 0.6667) < 1e-3
    assert len(scores["a.b"]["failures"]) == 1
    assert scores["c.d"]["accuracy"] == 1.0


def test_gate_blocks_on_any_failed_capability():
    rows = [_row("a.b", "name_from_desc", True), _row("a.b", "desc_from_name", False),
            _row("c.d", "name_from_desc", True)]
    rep = gate_report(_res(rows), threshold=1.0, expected_capabilities=["a.b", "c.d"])
    assert rep["passed_gate"] is False
    assert rep["failed_capabilities"] == 1
    assert rep["passed_capabilities"] == 1
    assert rep["coverage"] == 0.5


def test_gate_detects_missing_capability():
    rows = [_row("a.b", "name_from_desc", True)]
    rep = gate_report(_res(rows), expected_capabilities=["a.b", "c.d"])
    assert rep["missing_capabilities"] == ["c.d"]
    assert rep["passed_gate"] is False


class _FakeLedger:
    def __init__(self):
        self.calls = []

    def record(self, metrics, notes="", *, evaluation_matrix=None, task_names=None, stage_steps=None):
        self.calls.append({"metrics": metrics, "notes": notes})
        return {"ok": True}


def test_gate_and_record_skips_ledger_when_below_threshold():
    ledger = _FakeLedger()
    rows = [_row("a.b", "name_from_desc", True), _row("a.b", "desc_from_name", False)]
    rep = gate_and_record(ledger, _res(rows), threshold=1.0, expected_capabilities=["a.b"])
    assert rep["recorded"] is False and ledger.calls == []
    assert "未写入" in rep["note"]


def test_gate_and_record_writes_knowledge_when_all_pass():
    ledger = _FakeLedger()
    rows = [_row("a.b", "name_from_desc", True), _row("c.d", "desc_from_name", True)]
    rep = gate_and_record(ledger, _res(rows), threshold=1.0, expected_capabilities=["a.b", "c.d"])
    assert rep["recorded"] is True
    assert ledger.calls and ledger.calls[0]["metrics"] == {"knowledge": 1.0}


def test_force_records_even_when_gate_fails():
    ledger = _FakeLedger()
    rows = [_row("a.b", "name_from_desc", False)]
    rep = gate_and_record(ledger, _res(rows), expected_capabilities=["a.b"], force=True)
    assert rep["recorded"] is True and ledger.calls[0]["metrics"] == {"knowledge": 0.0}