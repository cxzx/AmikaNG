"""continual_overlap 单元测试：类别重叠流分类与 fresh/revisited 统计口径（纯标准库 + NumPy）。"""
from __future__ import annotations

import pytest

from amika_ng.selfmodel import continual_overlap as co


def test_classify_stream_three_types():
    disjoint = co.classify_stream([["a", "b"], ["c", "d"]])
    assert disjoint["stream_type"] == "disjoint"
    assert disjoint["has_overlap"] is False
    assert disjoint["revisit_ratio"] == 0.0
    assert disjoint["repeated_classes"] == []

    partial = co.classify_stream([["a", "b"], ["b", "c"]])
    assert partial["stream_type"] == "partial_overlap"
    assert partial["has_overlap"] is True
    assert partial["n_repeated_classes"] == 1
    assert partial["n_repeated_memberships"] == 1
    assert partial["revisit_ratio"] == pytest.approx(1 / 4)
    assert partial["repeated_classes"] == ["b"]

    exact = co.classify_stream([["a", "b"], ["a", "b"]])
    assert exact["stream_type"] == "exact_replay"
    assert exact["has_overlap"] is True
    assert exact["n_repeated_memberships"] == 2


def test_partial_overlap_fresh_vs_revisit_means():
    # 任务阶段：0=[a,b]，1=[b,c]，2=[b,c]
    # 阶段 1 的 b 是 revisit、c 是 fresh；阶段 2 的 b/c 都是 revisit，没有 fresh。
    scores = [
        [1.0, 0.5, 0.0],
        [0.2, 0.8, 0.4],
        [0.1, 0.7, 0.5],
    ]
    out = co.overlap_report(scores, [["a", "b"], ["b", "c"], ["b", "c"]],
                            class_order=["a", "b", "c"])
    assert out["status"] == "ok"
    assert out["stream"]["stream_type"] == "partial_overlap"
    # fresh 条目：阶段0 a=1.0,b=0.5；阶段1 c=0.4 -> 均值 0.633333...
    assert out["fresh_acc_mean"] == pytest.approx((1.0 + 0.5 + 0.4) / 3)
    # revisit 条目：阶段1 b=0.8；阶段2 b=0.7,c=0.5 -> 均值 0.666666...
    assert out["revisit_acc_mean"] == pytest.approx((0.8 + 0.7 + 0.5) / 3)
    assert out["revisit_gap"] == pytest.approx((0.8 + 0.7 + 0.5) / 3 - (1.0 + 0.5 + 0.4) / 3)
    assert out["revisit_signature"] == "neutral_within_tol"
    assert out["per_stage"][0]["n_revisited"] == 0
    assert out["per_stage"][0]["revisit_acc"] is None
    assert out["per_stage"][1]["fresh_acc"] == pytest.approx(0.4)
    assert out["per_stage"][1]["revisit_acc"] == pytest.approx(0.8)
    assert out["per_stage"][1]["revisit_gap"] == pytest.approx(0.4)
    assert out["per_stage"][1]["revisited_classes"] == ["b"]
    assert out["per_stage"][2]["fresh_acc"] is None
    assert out["per_stage"][2]["revisit_acc"] == pytest.approx(0.6)
    assert out["final_stage"]["stage"] == 2
    assert out["final_stage"]["fresh_acc"] is None
    assert out["final_stage"]["revisit_acc"] == pytest.approx(0.6)
    assert out["final_stage"]["revisit_gap"] is None


def test_exact_replay_revisit_better_signature():
    out = co.overlap_report(
        [[0.3, 0.4], [0.9, 0.8]],
        [["a", "b"], ["a", "b"]],
        class_order=["a", "b"],
    )
    assert out["stream"]["stream_type"] == "exact_replay"
    assert out["fresh_acc_mean"] == pytest.approx(0.35)
    assert out["revisit_acc_mean"] == pytest.approx(0.85)
    assert out["revisit_gap"] == pytest.approx(0.5)
    assert out["revisit_signature"] == "revisit_better"
    assert out["final_stage"]["revisit_acc"] == pytest.approx(0.85)


def test_disjoint_stream_revisit_is_not_applicable():
    out = co.overlap_report(
        [[1.0, 0.0, 0.0], [0.0, 0.8, 0.0], [0.0, 0.0, 0.6]],
        [["a"], ["b"], ["c"]],
        class_order=["a", "b", "c"],
    )
    assert out["stream"]["stream_type"] == "disjoint"
    assert out["fresh_acc_mean"] == pytest.approx((1.0 + 0.8 + 0.6) / 3)
    assert out["revisit_acc_mean"] is None
    assert out["revisit_gap"] is None
    assert out["revisit_signature"] == "not_applicable"
    assert out["final_stage"]["revisit_acc"] is None


def test_fresh_better_signature_and_weighted_gap():
    out = co.overlap_report(
        [[0.9, 0.0], [0.2, 0.8]],
        [["a"], ["a", "b"]],
        class_order=["a", "b"],
        tolerance=0.05,
    )
    assert out["fresh_acc_mean"] == pytest.approx((0.9 + 0.8) / 2)
    assert out["revisit_acc_mean"] == pytest.approx(0.2)
    assert out["revisit_gap"] == pytest.approx(0.2 - 0.85)
    assert out["revisit_signature"] == "fresh_better"
    assert out["per_stage"][1]["revisit_gap"] == pytest.approx(0.2 - 0.8)


def test_tolerance_boundary_and_neutral_signature():
    out = co.overlap_report(
        [[0.0, 0.5], [0.55, 0.0]],
        [["a", "b"], ["a", "b"]],
        class_order=["a", "b"],
        tolerance=0.05,
    )
    # fresh mean = (0+0.5)/2=0.25；revisit = (0.55+0.0)/2=0.275 -> gap=0.025
    assert out["revisit_gap"] == pytest.approx(0.025)
    assert out["revisit_signature"] == "neutral_within_tol"


def test_default_class_order_is_deterministic_and_inputs_not_mutated():
    tasks = [["b", "a"], ["b"]]
    scores = [[0.2, 0.8], [0.7, 0.0]]
    before = [list(r) for r in scores]
    out = co.overlap_report(scores, tasks)
    assert out["class_order"] == ["a", "b"]
    assert scores == before
    assert tasks == [["b", "a"], ["b"]]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"task_classes": [["a"], ["a"]], "class_scores": [[0.1], [float("nan")]], "class_order": ["a"]},
        {"task_classes": [["a"], []], "class_scores": [[0.1], [0.2]], "class_order": ["a"]},
        {"task_classes": [["a", "a"], ["b"]], "class_scores": [[0.1, 0.2], [0.3, 0.4]], "class_order": ["a", "b"]},
        {"task_classes": [["a"], ["b"]], "class_scores": [[0.1, 0.2]], "class_order": ["a", "b"]},
        {"task_classes": [["a"], ["b"]], "class_scores": [[0.1], [0.2]], "class_order": ["a", "c"]},
        {"task_classes": [["a"], ["b"]], "class_scores": [[0.1], [0.2]], "class_order": ["a"]},
        {"task_classes": [["a"], ["b"]], "class_scores": [[0.1], [0.2]], "class_order": ["a", "b"], "tolerance": -0.1},
        {"task_classes": [["a"]], "class_scores": [[0.1]], "class_order": ["a"]},
    ],
)
def test_validation_errors(kwargs):
    with pytest.raises(ValueError):
        co.overlap_report(kwargs["class_scores"], kwargs["task_classes"],
                          class_order=kwargs.get("class_order"),
                          tolerance=kwargs.get("tolerance", 0.05))
