# -*- coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import pytest
from thought_signature_demo import generate_signature, SAMPLE_RATE

MD_A = {"stages": 3, "stage_durations": [0.8, 1.2, 0.6],
        "stage_branches": [2, 5, 3], "confidence_range": [0.55, 0.90]}
MD_B = {"stages": 5, "stage_durations": [0.5, 0.9, 1.4, 0.7, 1.0],
        "stage_branches": [1, 2, 8, 4, 2], "confidence_range": [0.20, 0.45]}


def _gen(tmp_path, md, name="a.wav"):
    return generate_signature(md, tmp_path / name)


def test_generates_valid_wav(tmp_path):
    r = _gen(tmp_path, MD_A)
    assert r["valid"] and r["sample_rate"] == SAMPLE_RATE
    assert r["duration_s"] > 0
    assert Path(r["path"]).exists()


def test_deterministic(tmp_path):
    a1 = _gen(tmp_path, MD_A, "a1.wav")
    a2 = _gen(tmp_path, MD_A, "a2.wav")
    assert a1["sha256"] == a2["sha256"]


def test_distinct_inputs(tmp_path):
    a = _gen(tmp_path, MD_A)
    b = _gen(tmp_path, MD_B, "b.wav")
    assert a["sha256"] != b["sha256"]


@pytest.mark.parametrize("bad", [
    {}, {"stages": 0}, {"stages": "3"},
    {"stages": 3, "stage_durations": [0.1]},
    {"stages": 3, "stage_durations": [1, 1, 1], "stage_branches": [1, 1]},
    {"stages": 3, "stage_durations": [1, 1, 1], "stage_branches": [1, 1, 1],
     "confidence_range": [0.9, 0.2]},
])
def test_rejects_invalid(bad, tmp_path):
    with pytest.raises(ValueError):
        generate_signature(bad, tmp_path / "x.wav")
