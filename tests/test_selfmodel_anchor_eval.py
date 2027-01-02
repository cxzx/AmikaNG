"""anchor_eval 单元测试：持续学习锚点回归与 lessons-to-threshold 纯统计口径。"""
from __future__ import annotations

import pytest

from amika_ng.selfmodel import anchor_eval as ae


def test_lessons_to_threshold_first_pass_and_best():
    out = ae.lessons_to_threshold([100, 200, 300, 400], [0.2, 0.55, 0.81, 0.79], 0.8)
    assert out["passed"] is True
    assert out["first_pass_index"] == 2
    assert out["first_pass_lesson"] == 300.0
    assert out["best_score"] == pytest.approx(0.81)
    assert out["best_lesson"] == 300.0
    assert out["evaluations"] == 4


def test_lessons_to_threshold_immediate_and_never():
    first = ae.lessons_to_threshold([10, 20], [0.9, 0.95], 0.8)
    assert first["first_pass_index"] == 0
    assert first["first_pass_lesson"] == 10.0

    never = ae.lessons_to_threshold([10, 20], [0.1, 0.2], 0.8)
    assert never["passed"] is False
    assert never["first_pass_index"] is None
    assert never["first_pass_lesson"] is None
    assert never["best_score"] == pytest.approx(0.2)


def test_lessons_to_threshold_allows_repeated_lessons_and_exact_threshold():
    out = ae.lessons_to_threshold([0, 0, 50], [0.1, 0.8, 0.8], 0.8)
    assert out["first_pass_index"] == 1
    assert out["first_pass_lesson"] == 0.0
    assert out["best_lesson"] == 0.0


@pytest.mark.parametrize(
    "lessons,scores,threshold",
    [
        ([], [], 0.8),
        ([1, 2], [0.5], 0.8),
        ([2, 1], [0.5, 0.6], 0.8),
        ([1, float("nan")], [0.5, 0.6], 0.8),
        ([1, 2], [0.5, float("inf")], 0.8),
        ([1, 2], [0.5, 0.6], float("nan")),
    ],
)
def test_lessons_to_threshold_rejects_invalid_inputs(lessons, scores, threshold):
    with pytest.raises(ValueError):
        ae.lessons_to_threshold(lessons, scores, threshold)


def test_anchor_report_stable_and_improved():
    stable = ae.anchor_report(
        [0.9, 0.8],
        [0.9, 0.8],
        [0.88, 0.79],
        task_names=["old_a", "old_b"],
        tolerance=0.05,
    )
    assert stable["status"] == "ok"
    assert stable["verdict"] == "stable_within_tol"
    assert stable["regressed_vs_day_one"] == []
    assert stable["delta_vs_day_one"] == pytest.approx(-0.015)
    assert stable["worst_drop_vs_day_one"]["task"] == "old_a"

    improved = ae.anchor_report(
        [0.5, 0.5],
        [0.6, 0.6],
        [0.7, 0.7],
        tolerance=0.05,
    )
    assert improved["verdict"] == "improved_vs_day_one"
    assert improved["regressed_vs_day_one"] == []
    assert improved["regressed_vs_previous"] == []
    assert improved["delta_vs_day_one"] == pytest.approx(0.2)


def test_anchor_report_flags_day_one_regression_even_if_previous_was_worse():
    out = ae.anchor_report(
        [0.9, 0.9],
        [0.5, 0.5],
        [0.6, 0.88],
        task_names=["old_a", "old_b"],
        tolerance=0.05,
    )
    assert out["verdict"] == "day_one_regression"
    assert out["regressed_vs_day_one"] == ["old_a"]
    assert out["regressed_vs_previous"] == []
    assert out["delta_vs_previous"] == pytest.approx(0.24)
    assert out["delta_vs_day_one"] == pytest.approx(-0.16)
    assert out["worst_drop_vs_day_one"] == {"task": "old_a", "delta": pytest.approx(-0.3)}
    assert out["per_task"][0]["regressed_vs_day_one"] is True
    assert out["per_task"][0]["regressed_vs_previous"] is False


def test_anchor_report_flags_mean_and_each_task_regression():
    out = ae.anchor_report([0.8, 0.8], [0.8, 0.8], [0.70, 0.70], tolerance=0.05)
    assert out["delta_vs_day_one"] == pytest.approx(-0.1)
    assert out["regressed_vs_day_one"] == ["task_0", "task_1"]
    assert out["verdict"] == "day_one_regression"


def test_anchor_report_default_names_and_zero_day_one():
    out = ae.anchor_report([0.0, 0.0], [0.0, 0.0], [0.0, 0.0])
    assert out["verdict"] == "stable_within_tol"
    assert [x["task"] for x in out["per_task"]] == ["task_0", "task_1"]
    assert out["delta_vs_day_one"] == pytest.approx(0.0)


@pytest.mark.parametrize(
    "args,kwargs",
    [
        (([0.9, 0.8], [0.9], [0.9, 0.8]), {}),
        (([0.9, float("nan")], [0.9, 0.8], [0.9, 0.8]), {}),
        (([0.9, 0.8], [0.9, 0.8], [0.9, 0.8]), {"task_names": ["only_one"]}),
        (([0.9, 0.8], [0.9, 0.8], [0.9, 0.8]), {"task_names": "ab"}),
        (([0.9, 0.8], [0.9, 0.8], [0.9, 0.8]), {"task_names": ["a", "a"]}),
        (([0.9, 0.8], [0.9, 0.8], [0.9, 0.8]), {"tolerance": -0.1}),
        (([0.9, 0.8], [0.9, 0.8], [0.9, 0.8]), {"tolerance": float("nan")}),
    ],
)
def test_anchor_report_rejects_invalid_inputs(args, kwargs):
    with pytest.raises(ValueError):
        ae.anchor_report(*args, **kwargs)
