import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "single_variable_repro", ROOT / "experiments" / "single_variable_repro.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def _plan(**overrides):
    plan = {
        "independent_variable": "bits",
        "baseline": 4,
        "treatment": 8,
        "metric": "loss",
        "direction": "decrease",
        "threshold": 0.1,
        "min_paired_samples": 2,
    }
    plan.update(overrides)
    return plan


def _run(seed, bits, loss, **extra):
    return {
        "seed": seed,
        "config": {"bits": bits, "steps": 10, **extra},
        "metrics": {"loss": loss},
    }


def test_two_paired_seeds_pass():
    runs = [_run(1, 4, 6.0), _run(1, 8, 5.7), _run(2, 4, 6.1), _run(2, 8, 5.8)]
    result = mod.evaluate_plan(_plan(), runs)
    assert result["status"] == "pass"
    assert result["failure_categories"] == []
    assert abs(result["mean_improvement"] - 0.3) < 1e-9


def test_single_pair_is_rejected_even_with_large_effect():
    result = mod.evaluate_plan(_plan(), [_run(1, 4, 6.0), _run(1, 8, 1.0)])
    assert result["status"] == "reject"
    assert "insufficient_paired_samples" in result["failure_categories"]


def test_uncontrolled_variable_is_rejected():
    runs = [
        _run(1, 4, 6.0, steps=10),
        _run(1, 8, 5.0, steps=20),
        _run(2, 4, 6.0, steps=10),
        _run(2, 8, 5.0, steps=20),
    ]
    result = mod.evaluate_plan(_plan(), runs)
    assert result["status"] == "reject"
    assert "uncontrolled_variable" in result["failure_categories"]


def test_threshold_not_met_and_non_finite_are_rejected():
    runs = [_run(1, 4, 6.0), _run(1, 8, 5.95), _run(2, 4, 6.0), _run(2, 8, float("nan"))]
    result = mod.evaluate_plan(_plan(), runs)
    assert result["status"] == "reject"
    assert "metric_missing_or_non_finite" in result["failure_categories"]
    assert "threshold_not_met" in result["failure_categories"]


def test_real_mrd_case_is_rejected_not_misreported_as_reproduced():
    case = json.loads(
        (ROOT / "experiments" / "fixtures" / "t565_quant_mrd_case.json").read_text(encoding="utf-8")
    )
    result = mod.evaluate_plan(case["plan"], case["runs"])
    assert result["status"] == "reject"
    assert "insufficient_paired_samples" in result["failure_categories"]
    assert result["mean_improvement"] == 0.0
