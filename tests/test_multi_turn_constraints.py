# -*- coding: utf-8 -*-
"""T365 配套测试（观澜）。跑法：
C:\\Users\\Terry\\AppData\\Local\\Programs\\Python\\Python311\\python.exe -m pytest tests/test_multi_turn_constraints.py -q
"""
import importlib.util
import json
import sys
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1] / "experiments" / "multi_turn_constraints.py"
_spec = importlib.util.spec_from_file_location("mtc", _MODULE)
mtc = importlib.util.module_from_spec(_spec)
sys.modules["mtc"] = _spec.loader.exec_module(mtc) or mtc


def test_tracker_original_semantics():
    t = mtc.ConstraintTracker()
    t.apply([{"constraint_id": "a", "action": "add", "value": "x"}])
    assert t.active == {"a": "x"}
    t.apply([{"constraint_id": "a", "action": "update", "value": "y"}])
    assert t.active == {"a": "y"} and t.expired == {"a": "x"}
    t.apply([{"constraint_id": "a", "action": "remove"}])
    assert t.active == {} and t.expired == {"a": "y"}
    try:
        t.apply([{"constraint_id": "b", "action": "nope"}])
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_m2_perfect_and_decay():
    perfect = mtc.evaluate_case(mtc.PERFECT_CASE)
    assert perfect["m2_instruction_following"] == 1.0
    assert perfect["m5_long_term_consistency"] == 1.0
    assert perfect["checks_total"] == 2 and perfect["checks_passed"] == 2
    life = perfect["constraint_lifespans"]["c1"]
    assert life["born"] == 0 and life["died"] == 2 and life["adherence"] == 1.0

    decay = mtc.evaluate_case(mtc.DECAY_CASE)
    assert 0.0 < decay["m2_instruction_following"] < 1.0
    assert 0.0 < decay["m5_long_term_consistency"] < 1.0
    assert decay["checks_total"] == 4 and decay["checks_passed"] == 2
    trace = decay["trace"]
    assert trace[0]["active_after"] == ["c1"]
    assert trace[1]["active_after"] == ["c1"]
    assert trace[1]["apply_error"] is None


def test_self_test():
    result = mtc.self_test()
    assert result["ok"] is True
    assert result["perfect_m2"] == 1.0
    assert result["perfect_m5"] == 1.0
    assert 0.0 < result["decay_m2"] < 1.0
    assert 0.0 < result["decay_m5"] < 1.0


def test_report_shape_and_calibration():
    report = mtc.make_report({"c": mtc.PERFECT_CASE})
    assert report["calibration"] == "pending_docs"
    assert "c" in report["results"]
    assert report["results"]["c"]["m2_instruction_following"] == 1.0
    json.dumps(report)  # 必须可序列化


def test_no_checks_is_null_not_one():
    case = {"turns": [{"ops": [{"constraint_id": "a", "action": "add",
                                "value": "x"}], "output": ""}]}
    result = mtc.evaluate_case(case)
    assert result["m2_instruction_following"] is None
    assert result["m5_long_term_consistency"] is None
