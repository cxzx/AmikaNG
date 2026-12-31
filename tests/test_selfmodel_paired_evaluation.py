import pytest

from amika_ng.selfmodel.paired_evaluation import (
    multi_accounting_report,
    paired_contrast,
    validate_paired_design,
)


def _rows_from_diffs(diffs, *, treatment="intact", control="all_zero", metric="score",
                     accounting_unit="decisions", budgets=None):
    rows = []
    for seed, diff in enumerate(diffs):
        rows.append({
            "seed": seed,
            "arm": treatment,
            "metric": metric,
            "accounting_unit": accounting_unit,
            "value": float(diff + 1.0),
            "budget": 6 if budgets is None else budgets[seed],
        })
        rows.append({
            "seed": seed,
            "arm": control,
            "metric": metric,
            "accounting_unit": accounting_unit,
            "value": 1.0,
            "budget": 6 if budgets is None else budgets[seed],
        })
    return rows


def test_positive_paired_contrast_is_supported():
    res = paired_contrast(_rows_from_diffs([2, 3, 3, 1, 2, 4]))
    assert res["n_pairs"] == 6
    assert res["wins"] == 6 and res["losses"] == 0 and res["ties"] == 0
    assert res["mean_diff"] == pytest.approx(2.5)
    assert res["ci_low"] > 0.0
    assert res["verdict"] == "supported"
    assert res["budget_matched"] is True
    assert res["incomplete_seeds"] == []


def test_negative_paired_contrast_is_reported_as_negative():
    res = paired_contrast(_rows_from_diffs([-2, -3, -1, -4, -2, -3]))
    assert res["verdict"] == "negative"
    assert res["losses"] == 6
    assert res["ci_high"] < 0.0


def test_zero_centered_noisy_diffs_are_inconclusive():
    res = paired_contrast(_rows_from_diffs([10, -10, 10, -10, 10, -10]))
    assert res["mean_diff"] == pytest.approx(0.0)
    assert res["ci_low"] < 0.0 < res["ci_high"]
    assert res["verdict"] == "inconclusive"
    assert res["wins"] == 3 and res["losses"] == 3
    assert res["sign_test_p"] == pytest.approx(1.0)


def test_tie_only_is_inconclusive_and_single_pair_is_insufficient():
    ties = paired_contrast(_rows_from_diffs([0, 0, 0]))
    assert ties["ties"] == 3
    assert ties["verdict"] == "inconclusive"
    assert ties["sign_test_p"] == pytest.approx(1.0)

    one = paired_contrast(_rows_from_diffs([2]))
    assert one["n_pairs"] == 1
    assert one["verdict"] == "insufficient_data"
    assert one["mean_diff"] is None
    assert one["ci_low"] is None


def test_incomplete_pairs_are_dropped_and_reported():
    rows = _rows_from_diffs([2, 3])
    rows.append({
        "seed": 2, "arm": "intact", "metric": "score",
        "accounting_unit": "decisions", "value": 5.0,
    })
    res = paired_contrast(rows)
    assert res["n_pairs"] == 2
    assert res["seeds"] == [0, 1]
    assert res["incomplete_seeds"] == [
        {"seed": 2, "missing_arms": ["all_zero"]}
    ]
    assert res["verdict"] == "supported"

    design = validate_paired_design(
        rows, controls=("all_zero", "shuffled")
    )
    assert design["ok"] is False
    assert "missing_control_arm:shuffled" in design["issues"]
    assert any(i.startswith("incomplete_pairs:") for i in design["issues"])
    assert design["incomplete_seeds"]["2"] == ["all_zero", "shuffled"]


def test_duplicate_seed_rows_rejected():
    rows = _rows_from_diffs([2, 3])
    rows.append(dict(rows[0]))
    with pytest.raises(ValueError, match="duplicate_seed_row"):
        paired_contrast(rows)


def test_budget_mismatch_and_missing_budget_are_flagged():
    rows = _rows_from_diffs([2, 3, 4])
    rows[0]["budget"] = 7
    rows[4]["budget"] = 5
    res = paired_contrast(rows)
    assert res["budget_checked"] == 3
    assert res["budget_mismatches"] == 2
    assert res["budget_matched"] is False
    assert res["verdict"] == "supported"

    rows_partial = _rows_from_diffs([2, 3])
    rows_partial[2]["budget"] = None
    res2 = paired_contrast(rows_partial)
    assert res2["budget_checked"] == 1
    assert res2["budget_missing"] == 1
    assert res2["budget_matched"] is True

    rows_no_budget = _rows_from_diffs([2, 3])
    for row in rows_no_budget:
        row.pop("budget")
    res3 = paired_contrast(rows_no_budget)
    assert res3["budget_checked"] == 0
    assert res3["budget_matched"] is None


def test_bootstrap_is_deterministic_for_same_seed():
    rows = _rows_from_diffs([2, 3, 1, 4, 0, 5, -1])
    first = paired_contrast(rows, n_bootstrap=300, seed=17)
    second = paired_contrast(rows, n_bootstrap=300, seed=17)
    assert first == second
    assert first["ci_low"] <= first["mean_diff"] <= first["ci_high"]


def test_multi_accounting_report_breaks_out_units_and_controls():
    rows = []
    for seed in range(4):
        for arm, base in (("intact", 4.0), ("all_zero", 1.0), ("shuffled", 2.0)):
            for unit, scale in (("decisions", 1.0), ("time", 0.5)):
                rows.append({
                    "seed": seed,
                    "arm": arm,
                    "metric": "score",
                    "accounting_unit": unit,
                    "value": base * scale + seed * 0.1,
                    "budget": 6.0,
                })
    report = multi_accounting_report(
        rows,
        controls=("all_zero", "shuffled"),
        metrics=("score",),
        accounting_units=("decisions", "time"),
        n_bootstrap=100,
        seed=3,
    )
    assert report["kind"] == "paired_multi_accounting_report"
    assert len(report["contrasts"]) == 4
    assert report["ok"] is True
    assert report["issues"] == []
    assert all(c["verdict"] == "supported" for c in report["contrasts"])
    assert report["verdict_counts"]["supported"] == 4

    rows_with_bad_budget = [dict(r) for r in rows]
    rows_with_bad_budget[0]["budget"] = 9.0
    report2 = multi_accounting_report(
        rows_with_bad_budget,
        controls=("all_zero",),
        metrics=("score",),
        accounting_units=("decisions",),
        n_bootstrap=50,
    )
    assert report2["ok"] is False
    assert any("budget_mismatch" in issue for issue in report2["issues"])


def test_invalid_inputs_and_options_rejected():
    rows = _rows_from_diffs([2, 3])
    bad = [dict(r) for r in rows]
    bad[0]["value"] = float("nan")
    with pytest.raises(ValueError):
        paired_contrast(bad)

    bad2 = [dict(r) for r in rows]
    bad2[0]["arm"] = ""
    with pytest.raises(ValueError):
        paired_contrast(bad2)

    with pytest.raises(ValueError):
        paired_contrast(rows, treatment="intact", control="intact")
    with pytest.raises(ValueError):
        paired_contrast(rows, n_bootstrap=0)
    with pytest.raises(ValueError):
        paired_contrast(rows, confidence=1.0)
    with pytest.raises(ValueError):
        paired_contrast(rows, min_pairs=0)
    with pytest.raises(ValueError):
        paired_contrast(rows, budget_tolerance=-1.0)
