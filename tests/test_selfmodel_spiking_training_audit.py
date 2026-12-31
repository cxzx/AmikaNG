import json
import math

import pytest

from amika_ng.selfmodel.spiking_training_audit import (
    audit_spiking_training_paths,
    audit_spiking_training_report,
)


def _report(**overrides):
    base = {
        "kind": "amika_spiking_transformer_80m_colab_train",
        "params": 78_536_592,
        "start_step": 950,
        "steps_total_target": 10450,
        "gate_acc_threshold": 0.80,
        "gate_pass": False,
        "best_val_loss": 4.728635,
        "val": {
            "val_loss": 4.728635,
            "val_token_acc": 0.098413,
            "mean_firing_rate": 0.4016,
            "val_tokens": 648,
            "val_batches": 16,
        },
    }
    base.update(overrides)
    return base


def test_honest_blocked_report_is_ok_but_not_promoted():
    res = audit_spiking_training_report(
        _report(),
        eval_compare=[
            {"step": 675, "val_loss": 4.746426, "val_token_acc": 0.098303},
            {"step": 950, "val_loss": 4.728635, "val_token_acc": 0.098413},
        ],
    )
    assert res["ok"] is True
    assert res["status"] == "gate_blocked"
    assert res["gate_pass"] is False
    assert res["gate_pass_consistent"] is True
    assert res["expected_gate_by_metrics"] is False
    assert res["online_replacement_allowed"] is False
    assert res["issues"] == []
    assert res["summary"]["best_eval"] == {
        "step": 950, "val_loss": 4.728635, "val_token_acc": 0.098413
    }


def test_fake_gate_pass_true_below_threshold_is_invalid():
    res = audit_spiking_training_report(_report(gate_pass=True))
    assert res["ok"] is False
    assert res["status"] == "invalid_report"
    assert any(i.startswith("gate_pass_inconsistent") for i in res["issues"])
    assert res["online_replacement_allowed"] is False


def test_zero_or_saturated_firing_rate_flagged():
    zero = _report(val={"val_loss": 3.0, "val_token_acc": 0.9, "mean_firing_rate": 0.0}, gate_pass=True)
    res = audit_spiking_training_report(zero)
    assert res["ok"] is False
    assert any("mean_firing_rate_out_of_range" == i for i in res["issues"])
    assert any(i.startswith("gate_pass_inconsistent") for i in res["issues"])

    saturated = _report(val={"val_loss": 4.7, "val_token_acc": 0.1, "mean_firing_rate": 0.75})
    res2 = audit_spiking_training_report(saturated)
    assert res2["ok"] is True
    assert any("firing_rate_saturated" in w for w in res2["warnings"])


def test_missing_or_non_finite_fields_rejected():
    bad = _report(val={"val_loss": float("nan"), "val_token_acc": 0.1, "mean_firing_rate": 0.4})
    res = audit_spiking_training_report(bad)
    assert res["ok"] is False
    assert "non_finite:val_loss" in res["issues"]

    missing = _report()
    miss_val = dict(missing["val"])
    miss_val.pop("val_loss")
    missing["val"] = miss_val
    res2 = audit_spiking_training_report(missing)
    assert "non_finite:val_loss" in res2["issues"]

    missing_key = _report()
    missing_key.pop("params")
    res3 = audit_spiking_training_report(missing_key)
    assert "missing_key:params" in res3["issues"]


def test_conservative_flag_when_metrics_reach_threshold():
    res = audit_spiking_training_report(
        _report(val={"val_loss": 2.5, "val_token_acc": 0.85, "mean_firing_rate": 0.3})
    )
    assert res["ok"] is True
    assert res["status"] == "gate_blocked"
    assert any("gate_pass_conservative" in w for w in res["warnings"])


def test_passed_gate_still_requires_review_and_never_auto_promotes():
    res = audit_spiking_training_report(
        _report(
            gate_pass=True,
            val={"val_loss": 2.5, "val_token_acc": 0.85, "mean_firing_rate": 0.3},
        )
    )
    assert res["ok"] is True
    assert res["status"] == "gate_passed_needs_review"
    assert res["gate_pass_consistent"] is True
    assert res["online_replacement_allowed"] is False


def test_eval_compare_mismatch_and_pass_contradiction_are_warnings():
    res = audit_spiking_training_report(
        _report(best_val_loss=4.72, gate_pass=False),
        eval_compare=[
            {"step": 950, "val_loss": 4.60, "val_token_acc": 0.85},
            {"step": 975, "val_loss": 4.73, "val_token_acc": 0.09},
        ],
    )
    assert res["ok"] is True
    assert any("best_val_loss_mismatch" in w for w in res["warnings"])
    assert any("eval_compare_shows_pass_but_report_gate_false" in w for w in res["warnings"])
    assert res["summary"]["best_eval"]["step"] == 950


def test_train_log_skips_and_corrupt_lines_are_warnings(tmp_path):
    report = _report()
    report_path = tmp_path / "training_report.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    log_path = tmp_path / "train_log.jsonl"
    log_path.write_text(
        "\n".join([
            json.dumps({"step": 951, "loss": 5.1, "step_applied": True, "grad_skipped": 0}),
            json.dumps({"step": 952, "loss": 5.0, "step_applied": False, "grad_skipped": 1}),
            json.dumps({"step": 953, "loss": float("inf"), "step_applied": True}),
            "{bad json",
        ]),
        encoding="utf-8",
    )
    res = audit_spiking_training_paths(report_path, train_log_path=log_path)
    assert res["ok"] is True
    assert any("train_log_non_finite_loss_rows" in w for w in res["warnings"])
    assert any("train_log_skipped_step_rows" in w for w in res["warnings"])


def test_invalid_report_input_raises():
    with pytest.raises(ValueError):
        audit_spiking_training_report("not-a-dict")
