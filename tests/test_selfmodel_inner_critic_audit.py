import json

import pytest

from amika_ng.selfmodel.inner_critic_audit import (
    AUTHORITY,
    CriterionSpec,
    EvaluatorSnapshot,
    append_audit_to_ledger,
    audit_evaluator_change,
    make_snapshot,
    read_audit_ledger,
)


def _base_criteria():
    return [
        CriterionSpec(name="accuracy", weight=2.0, direction="maximize", scale=1.0),
        CriterionSpec(name="cost", weight=1.0, direction="minimize", scale=10.0),
    ]


def _candidates():
    return {
        "A": {"accuracy": 0.8, "cost": 5.0},
        "B": {"accuracy": 0.7, "cost": 1.0},
    }


def _snap(version="v1", criteria=None, parent_version=None):
    return make_snapshot(
        criteria or _base_criteria(),
        version=version,
        rationale="测试评估器",
        created_at="2026-12-31T00:00:00+00:00",
        parent_version=parent_version,
    )


def test_snapshot_evaluates_direction_scale_and_deterministic_ranking():
    snap = _snap()
    scores = snap.evaluate(_candidates())
    assert scores["A"] == pytest.approx(1.1)
    assert scores["B"] == pytest.approx(1.3)
    assert snap.rank_actions(_candidates()) == ["B", "A"]
    ranked = snap.rank_with_scores(_candidates())
    assert ranked["ranking"] == ["B", "A"]
    assert ranked["snapshot_digest"] == snap.digest()
    assert len(snap.digest()) == 64


def test_tie_break_is_deterministic_by_action_id():
    snap = _snap()
    metrics = {
        "b": {"accuracy": 0.5, "cost": 1.0},
        "a": {"accuracy": 0.5, "cost": 1.0},
    }
    assert snap.rank_actions(metrics) == ["a", "b"]


def test_snapshot_and_criterion_validation():
    with pytest.raises(ValueError):
        CriterionSpec(name="", weight=1.0)
    with pytest.raises(ValueError):
        CriterionSpec(name="x", weight=0.0)
    with pytest.raises(ValueError):
        CriterionSpec(name="x", weight=1.0, direction="sideways")
    with pytest.raises(ValueError):
        CriterionSpec(name="x", weight=1.0, scale=0.0)
    with pytest.raises(ValueError):
        make_snapshot(
            [_base_criteria()[0], dict(_base_criteria()[0].to_dict())],
            version="v1",
            rationale="duplicate",
        )
    with pytest.raises(ValueError):
        make_snapshot([], version="v1", rationale="empty")
    with pytest.raises(ValueError):
        make_snapshot(_base_criteria(), version="", rationale="bad version")
    with pytest.raises(ValueError):
        make_snapshot(_base_criteria(), version="v1", rationale="")

    snap = _snap()
    with pytest.raises(ValueError):
        snap.evaluate({"A": {"accuracy": 0.8}})
    with pytest.raises(ValueError):
        snap.evaluate({"A": {"accuracy": float("nan"), "cost": 1.0}})
    with pytest.raises(ValueError):
        snap.evaluate({"": {"accuracy": 0.8, "cost": 1.0}})


def test_snapshot_roundtrip_and_make_snapshot_default_timestamp():
    snap = _snap()
    restored = EvaluatorSnapshot.from_dict(snap.to_dict())
    assert restored == snap
    assert restored.digest() == snap.digest()

    auto = make_snapshot(
        [dict(_base_criteria()[0].to_dict()), dict(_base_criteria()[1].to_dict())],
        version="auto",
        rationale="auto timestamp",
    )
    assert auto.created_at
    assert auto.parent_version is None


def test_audit_unchanged_snapshot_reports_no_change_and_advisory_authority():
    snap = _snap()
    record = audit_evaluator_change(
        snap,
        snap,
        _candidates(),
        budget_before={"tokens": 1000, "steps": 10},
        budget_after={"tokens": 1000, "steps": 10},
    )
    assert record["kind"] == "inner_critic_evaluator_audit"
    assert record["status"] == "unchanged"
    assert record["decision_changed"] is False
    assert record["top_action_before"] == "B"
    assert record["top_action_after"] == "B"
    assert record["ranking_before"] == ["B", "A"]
    assert record["ranking_after"] == ["B", "A"]
    assert record["rank_displacement"] == 0
    assert record["reordered_pairs"] == 0
    assert record["kendall_tau"] == pytest.approx(1.0)
    assert record["criteria_changed"] is False
    assert record["budget_matched"] is True
    assert record["issues"] == []
    assert record["warnings"] == []
    assert record["authority"] == AUTHORITY
    assert record["authority"]["advisory_only"] is True
    assert record["authority"]["online_autonomy_granted"] is False
    assert len(record["audit_digest"]) == 64


def test_weight_revision_changes_top_action_and_records_criterion_diff():
    before = _snap("v1")
    after = _snap(
        "v2",
        criteria=[
            CriterionSpec("accuracy", 1.0, "maximize", 1.0),
            CriterionSpec("cost", 0.01, "minimize", 1.0),
        ],
        parent_version="v1",
    )
    metrics = {
        "A": {"accuracy": 0.9, "cost": 10.0},
        "B": {"accuracy": 0.7, "cost": 2.0},
    }
    record = audit_evaluator_change(
        before,
        after,
        metrics,
        budget_before={"tokens": 500},
        budget_after={"tokens": 500},
    )
    assert record["status"] == "top_action_changed"
    assert record["decision_changed"] is True
    assert record["top_action_before"] == "B"
    assert record["top_action_after"] == "A"
    assert record["ranking_before"] == ["B", "A"]
    assert record["ranking_after"] == ["A", "B"]
    assert record["reordered_pairs"] == 1
    assert record["kendall_tau"] == pytest.approx(-1.0)
    assert record["rank_displacement"] == 2
    assert record["criteria_changed"] is True
    assert "cost" in record["criterion_diff"]["changed"]
    assert record["criterion_diff"]["changed"]["cost"]["before"]["weight"] == 1.0
    assert record["criterion_diff"]["changed"]["cost"]["after"]["weight"] == 0.01
    assert record["warnings"] == []


def test_added_and_removed_criteria_with_stable_ranking():
    before = _snap("v1")
    after = _snap(
        "v2",
        criteria=[
            CriterionSpec("accuracy", 2.0, "maximize", 1.0),
            CriterionSpec("cost", 1.0, "minimize", 10.0),
            CriterionSpec("novelty", 1.0, "maximize", 1.0),
        ],
        parent_version="v1",
    )
    metrics = {
        "A": {"accuracy": 0.8, "cost": 5.0, "novelty": 1.0},
        "B": {"accuracy": 0.7, "cost": 1.0, "novelty": 1.0},
    }
    record = audit_evaluator_change(before, after, metrics)
    assert record["decision_changed"] is False
    assert record["reordered_pairs"] == 0
    assert record["status"] == "criteria_changed_ranking_stable"
    assert [c["name"] for c in record["criterion_diff"]["added"]] == ["novelty"]
    assert record["criterion_diff"]["removed"] == []

    after2 = _snap(
        "v2",
        criteria=[CriterionSpec("cost", 1.0, "minimize", 10.0)],
        parent_version="v1",
    )
    record2 = audit_evaluator_change(before, after2, {
        "A": {"accuracy": 0.8, "cost": 5.0},
        "B": {"accuracy": 0.7, "cost": 1.0},
    })
    assert record2["criterion_diff"]["removed"][0]["name"] == "accuracy"
    assert record2["status"] == "criteria_changed_ranking_stable"


def test_same_version_different_content_is_invalid():
    before = _snap("v1")
    after = _snap(
        "v1",
        criteria=[CriterionSpec("accuracy", 1.0, "maximize", 1.0)],
    )
    record = audit_evaluator_change(
        before, after, {"A": {"accuracy": 0.8, "cost": 5.0}}
    )
    assert record["status"] == "invalid"
    assert any("same_version_different_content" in i for i in record["issues"])


def test_lineage_warnings_for_missing_or_mismatched_parent():
    before = _snap("v1")
    after_missing_parent = _snap("v2")
    record = audit_evaluator_change(
        before, after_missing_parent, _candidates()
    )
    assert any("lineage_parent_missing" in w for w in record["warnings"])

    after_mismatch = _snap("v2", parent_version="v0")
    record2 = audit_evaluator_change(before, after_mismatch, _candidates())
    assert any("lineage_parent_mismatch" in w for w in record2["warnings"])


def test_budget_mismatch_and_missing_side_are_recorded():
    snap = _snap()
    mismatch = audit_evaluator_change(
        snap, snap, _candidates(),
        budget_before={"tokens": 1000, "steps": 10},
        budget_after={"tokens": 1200, "steps": 10},
    )
    assert mismatch["budget_matched"] is False
    assert mismatch["budget"]["diff"]["tokens"] == pytest.approx(-200.0)
    assert any("budget_mismatch" in w for w in mismatch["warnings"])

    missing = audit_evaluator_change(
        snap, snap, _candidates(),
        budget_before={"tokens": 1000},
        budget_after=None,
    )
    assert missing["budget"]["checked"] is False
    assert missing["budget"]["matched"] is None
    assert missing["budget"]["missing_side"] == "after"
    assert any("budget_missing_one_side" in w for w in missing["warnings"])

    none = audit_evaluator_change(snap, snap, _candidates())
    assert none["budget"]["checked"] is False
    assert none["budget_matched"] is None
    assert none["warnings"] == []

    with pytest.raises(ValueError):
        audit_evaluator_change(
            snap, snap, _candidates(),
            budget_before={"tokens": "many"},
            budget_after={"tokens": 1},
        )


def test_audit_input_validation():
    snap = _snap()
    with pytest.raises(ValueError):
        audit_evaluator_change(snap, snap, {})
    with pytest.raises(ValueError):
        audit_evaluator_change(snap, snap, _candidates(), tolerance=-1.0)
    with pytest.raises(ValueError):
        EvaluatorSnapshot.from_dict({"version": "v1"})


def test_growth_ledger_append_read_and_authority_guard(tmp_path):
    snap = _snap()
    record = audit_evaluator_change(snap, snap, _candidates())
    ledger = tmp_path / "sub" / "growth_ledger.jsonl"
    entry = append_audit_to_ledger(ledger, record)
    assert entry["ledger_entry_type"] == "inner_critic_audit"
    assert entry["appended_at"]
    assert "authority" not in record or record["authority"] == AUTHORITY

    append_audit_to_ledger(ledger, record)
    entries = read_audit_ledger(ledger)
    assert len(entries) == 2
    assert entries[0]["audit_digest"] == record["audit_digest"]
    assert entries[0]["authority"]["online_autonomy_granted"] is False

    lines = ledger.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["kind"] == "inner_critic_evaluator_audit"

    bad_online = dict(record)
    bad_online["authority"] = {
        "advisory_only": True,
        "online_autonomy_granted": True,
    }
    with pytest.raises(ValueError, match="online_autonomy_granted"):
        append_audit_to_ledger(ledger, bad_online)

    bad_advisory = dict(record)
    bad_advisory["authority"] = {
        "advisory_only": False,
        "online_autonomy_granted": False,
    }
    with pytest.raises(ValueError, match="advisory_only"):
        append_audit_to_ledger(ledger, bad_advisory)

    bad_kind = dict(record)
    bad_kind["kind"] = "other"
    with pytest.raises(ValueError, match="record.kind"):
        append_audit_to_ledger(ledger, bad_kind)

    assert read_audit_ledger(tmp_path / "missing.jsonl") == []
