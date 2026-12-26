"""trace_eval 单元测试：Agent 工具轨迹与回复约束的确定性评测（纯标准库）。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from amika_ng.selfmodel import trace_eval as te

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_normalize_call_ignores_key_order():
  a = te.normalize_call({"name": "search", "args": {"q": "龙女", "n": 3}})
  b = te.normalize_call({"tool": "search", "arguments": {"n": 3, "q": "龙女"}})
  assert a == b == ("search", '{"n":3,"q":"龙女"}')


def test_in_order_allows_extra_calls_but_keeps_full_score():
  expected = [{"name": "search", "args": {"q": "a"}}, {"name": "read", "args": {"id": 1}}]
  actual = [
      {"name": "plan", "args": {}},
      {"name": "search", "args": {"q": "a"}},
      {"name": "read", "args": {"id": 1}},
      {"name": "summary", "args": {}},
  ]
  report = te.compare_trajectory(expected, actual, mode="in_order")
  assert report["score"] == 1.0
  assert report["matched"] == 2
  assert len(report["extra"]) == 2
  assert report["missing"] == []


def test_in_order_penalizes_wrong_sequence():
  expected = [{"name": "a", "args": {}}, {"name": "b", "args": {}}]
  actual = [{"name": "b", "args": {}}, {"name": "a", "args": {}}]
  report = te.compare_trajectory(expected, actual, mode="in_order")
  assert report["score"] == 0.5
  assert report["order_ok"] is False
  assert len(report["missing"]) == 1


def test_exact_mode_rejects_extra_calls():
  expected = [{"name": "a", "args": {}}]
  actual = [{"name": "a", "args": {}}, {"name": "b", "args": {}}]
  assert te.compare_trajectory(expected, actual, mode="exact")["score"] == 0.0
  assert te.compare_trajectory(expected, expected, mode="exact")["score"] == 1.0


def test_any_order_ignores_sequence():
  expected = [{"name": "a", "args": {}}, {"name": "b", "args": {}}]
  actual = [{"name": "b", "args": {}}, {"name": "a", "args": {}}]
  assert te.compare_trajectory(expected, actual, mode="any_order")["score"] == 1.0


def test_unknown_mode_raises():
  with pytest.raises(ValueError):
    te.compare_trajectory([], [], mode="fuzzy")


def test_empty_expectation_is_not_a_free_pass():
  assert te.compare_trajectory([], [], mode="in_order")["score"] == 1.0
  report = te.compare_trajectory([], [{"name": "shell", "args": {}}], mode="in_order")
  assert report["score"] == 0.0
  assert "期望无工具调用" in report["note"]


def test_check_response_flags_empty_and_forbidden():
  assert te.check_response("   ")["ok"] is False
  ok = te.check_response("已为您开启会议室灯。", must_contain=["会议室"], must_not_contain=["失败"])
  assert ok["ok"] is True and ok["score"] == 1.0
  bad = te.check_response("操作失败，未找到设备。", must_contain=["已完成"], must_not_contain=["失败"])
  assert bad["ok"] is False
  assert any("缺少必须内容" in r for r in bad["reasons"])
  assert any("出现禁止内容" in r for r in bad["reasons"])


def test_check_response_length_bounds():
  assert te.check_response("短", min_chars=5)["ok"] is False
  assert te.check_response("x" * 20, max_chars=10)["ok"] is False


def test_score_case_unspecified_is_not_scored():
  result = te.score_case({"id": "c1"}, {"tool_calls": [], "response": "随便"})
  assert result["status"] == "unspecified"
  assert result["score"] is None


def test_score_case_weighted_combination():
  case = {
      "id": "c2",
      "expected_tools": [{"name": "a", "args": {}}, {"name": "b", "args": {}}],
      "must_contain": ["完成"],
  }
  trace = {"tool_calls": [{"name": "a", "args": {}}], "response": "任务已完成"}
  result = te.score_case(case, trace, trajectory_weight=0.6)
  # 轨迹 0.5、回复 1.0，权重 0.6/0.4 → 0.7
  assert result["score"] == pytest.approx(0.7)
  assert result["weights"] == {"trajectory": 0.6, "response": 0.4}


def test_aggregate_insufficient_when_nothing_scored():
  summary = te.aggregate([{"id": "x", "score": None}, {"id": "y", "score": None}])
  assert summary["verdict"] == "insufficient"
  assert summary["mean"] is None


def test_aggregate_mean_and_failed_ids():
  summary = te.aggregate(
      [{"id": "a", "score": 1.0}, {"id": "b", "score": 0.5}, {"id": "c", "score": None}],
      threshold=0.8,
  )
  assert summary["mean"] == pytest.approx(0.75)
  assert summary["pass_rate"] == pytest.approx(0.5)
  assert summary["failed_ids"] == ["b"]
  assert summary["unspecified"] == 1


def test_regression_check_detects_drop_and_lists_new_cases():
  baseline = {"a": 1.0, "b": 0.9}
  current = {"a": 1.0, "b": 0.6, "c": 0.95}
  report = te.regression_check(baseline, current, tolerance=0.02)
  assert report["verdict"] == "regressed"
  assert report["regressed"] == ["b"]
  assert report["new_cases"] == ["c"]
  # 共同用例只有 a、b：(0 + (-0.3)) / 2
  assert report["delta"] == pytest.approx(-0.15)


def test_regression_without_common_cases_is_insufficient():
  report = te.regression_check({"a": 1.0}, {"b": 1.0})
  assert report["verdict"] == "insufficient"


def test_evaluate_marks_missing_trace():
  results = te.evaluate([{"id": "a", "must_contain": ["好"]}], {})
  assert results[0]["status"] == "missing_trace"
  assert results[0]["score"] is None


def test_cli_end_to_end(tmp_path):
  evalset = tmp_path / "evalset.json"
  traces = tmp_path / "traces.json"
  baseline = tmp_path / "baseline.json"
  evalset.write_text(json.dumps({"cases": [
      {"id": "c1", "expected_tools": [{"name": "a", "args": {}}], "must_contain": ["完成"]},
      {"id": "c2", "expected_tools": [{"name": "b", "args": {}}]},
  ]}, ensure_ascii=False), encoding="utf-8")
  traces.write_text(json.dumps({"traces": {
      "c1": {"tool_calls": [{"name": "a", "args": {}}], "response": "已完成"},
      "c2": {"tool_calls": [], "response": "没做"},
  }}, ensure_ascii=False), encoding="utf-8")
  baseline.write_text(json.dumps({"c1": 1.0, "c2": 1.0}), encoding="utf-8")

  proc = subprocess.run(
      [sys.executable, "-m", "amika_ng.selfmodel.trace_eval",
       "--evalset", str(evalset), "--traces", str(traces),
       "--baseline", str(baseline), "--json"],
      cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8",
  )
  assert proc.returncode == 0, proc.stderr
  payload = json.loads(proc.stdout)
  assert payload["summary"]["scored"] == 2
  assert payload["summary"]["failed_ids"] == ["c2"]
  assert payload["regression"]["regressed"] == ["c2"]