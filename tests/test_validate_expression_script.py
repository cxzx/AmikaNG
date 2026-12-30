# -*- coding: utf-8 -*-
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from validate_expression_script import validate  # noqa: E402

GOOD = {
    "version": "0.1", "script_id": "t", "duration_ms": 2000,
    "events": [
        {"type": "expression", "name": "smile_soft", "t_ms": 0, "dur_ms": 1200},
        {"type": "blink", "t_ms": 500, "dur_ms": 120, "priority": 5},
        {"type": "hold", "t_ms": 1200},
        {"type": "expression", "name": "neutral", "t_ms": 1300, "dur_ms": 700},
    ],
}


def test_good_script_passes():
    assert validate(GOOD) == []


def test_bad_name_rejected():
    bad = json.loads(json.dumps(GOOD))
    bad["events"][0]["name"] = "wink_hard"
    errs = validate(bad)
    assert any("非法 name" in e for e in errs)


def test_missing_duration_rejected():
    bad = json.loads(json.dumps(GOOD))
    del bad["events"][0]["dur_ms"]
    errs = validate(bad)
    assert any("缺 dur_ms" in e for e in errs)


def test_duration_mismatch_rejected():
    bad = json.loads(json.dumps(GOOD))
    bad["duration_ms"] = 9999
    errs = validate(bad)
    assert any("偏差 >50ms" in e for e in errs)


def test_cli_end_to_end():
    with tempfile.NamedTemporaryFile("w", suffix=".json",
                                     delete=False, encoding="utf-8") as f:
        json.dump(GOOD, f, ensure_ascii=False)
        path = f.name
    r = subprocess.run([sys.executable,
                        os.path.join(ROOT, "scripts",
                                     "validate_expression_script.py"), path],
                       capture_output=True, text=True)
    os.unlink(path)
    assert r.returncode == 0 and "OK" in r.stdout
