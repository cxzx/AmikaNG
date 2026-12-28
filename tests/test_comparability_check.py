# -*- coding: utf-8 -*-
"""T314: comparability_check 比对逻辑测试。"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "comparability_check.py"


def make(tmp_path, **over):
    base = dict(seed=42, n=1000, vocab=760, steps=10,
                metric_name="loss", metric_value=2.5, n_runs=1)
    base.update(over)
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = tmp_path / "r.json"
    p.write_text(json.dumps(base), encoding="utf-8")
    return p


def run(a, b):
    return subprocess.run([sys.executable, str(SCRIPT), str(a), str(b)],
                          capture_output=True, text=True)


def test_comparable(tmp_path):
    a, b = make(tmp_path, metric_value=2.5), make(tmp_path / "x", metric_value=2.4)
    assert run(a, b).returncode == 0


def test_seed_mismatch(tmp_path):
    a, b = make(tmp_path, seed=42), make(tmp_path / "x", seed=7)
    assert run(a, b).returncode == 1
    assert "seed" in run(a, b).stdout


def test_missing_field(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"seed": 1}), encoding="utf-8")
    assert run(p, p).returncode == 1


def test_file_missing(tmp_path):
    assert run(tmp_path / "no.json", make(tmp_path)).returncode == 2
