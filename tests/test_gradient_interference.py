# -*- coding: utf-8 -*-
"""T240 梯度干扰预警机制单元测试（RED→GREEN 覆盖核心路径）。"""
import json
import math
import os
import sys

import pytest

# 允许从仓库根直接运行 pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from experiments.gradient_interference import (  # noqa: E402
    ArtifactWriter,
    InterferenceResult,
    Thresholds,
    detect_interference,
    detect_many,
    gradient_cosine,
    interference_score,
    summarize,
)


def test_cosine_same_direction():
    assert gradient_cosine([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]) == pytest.approx(1.0)


def test_cosine_opposite_direction():
    assert gradient_cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)


def test_cosine_orthogonal():
    assert gradient_cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_cosine_zero_vector_is_zero():
    assert gradient_cosine([0.0, 0.0], [1.0, 2.0]) == 0.0


def test_cosine_length_mismatch_raises():
    with pytest.raises(ValueError):
        gradient_cosine([1.0, 2.0], [1.0])


def test_cosine_nan_raises():
    with pytest.raises(ValueError):
        gradient_cosine([float("nan"), 1.0], [1.0, 1.0])


def test_interference_score_range():
    s = interference_score([1.0, 0.0], [-1.0, 0.0])
    assert s == pytest.approx(2.0)


def test_levels_default_thresholds():
    # 同向 -> ok
    r_ok = detect_interference([1.0, 0.0], [1.0, 0.0])
    assert r_ok.level == "ok"
    # 正交 -> warn（cosine=0 <= warn_cosine=0）
    r_warn = detect_interference([1.0, 0.0], [0.0, 1.0])
    assert r_warn.level == "warn"
    # 反向 -> alert
    r_alert = detect_interference([1.0, 0.0], [-1.0, 0.0])
    assert r_alert.level == "alert"


def test_custom_thresholds():
    th = Thresholds(warn_cosine=0.5, alert_cosine=0.0)
    r = detect_interference([1.0, 0.0], [0.0, 1.0], thresholds=th)
    assert r.level == "alert"  # cosine=0 <= alert_cosine=0


def test_detect_many_and_summarize():
    pairs = [
        ([1.0, 0.0], [1.0, 0.0]),
        ([1.0, 0.0], [0.0, 1.0]),
        ([1.0, 0.0], [-1.0, 0.0]),
    ]
    results = detect_many(pairs, tag="unit")
    assert [r.level for r in results] == ["ok", "warn", "alert"]
    s = summarize(results)
    assert s["count"] == 3
    assert s["ok"] == 1 and s["warn"] == 1 and s["alert"] == 1
    assert s["min_cosine"] == pytest.approx(-1.0)


def test_artifact_writer(tmp_path):
    w = ArtifactWriter(root=str(tmp_path / "gi"))
    w.add(detect_interference([1.0, 0.0], [-1.0, 0.0], step=7, tag="t"))
    path = w.flush(name="demo")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["summary"]["alert"] == 1
    assert data["records"][0]["step"] == 7
