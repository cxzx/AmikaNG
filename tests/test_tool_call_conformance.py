"""工具调用一致性评测器的硬断言（离线，不依赖任何模型或外部框架）。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("tool_call_conformance",
                                               ROOT / "eval" / "tool_call_conformance.py")
tcc = importlib.util.module_from_spec(_spec)
sys.modules["tool_call_conformance"] = tcc
_spec.loader.exec_module(tcc)

FIXTURE = ROOT / "eval" / "fixtures" / "tool_call_cases.json"


def _case(**kw):
    base = {"id": "c1", "category": "simple", "message": "m", "tools": [], "expect_tools": []}
    base.update(kw)
    return base


def test_parse_fenced_and_openai_style():
    fenced = '```json\n{"name": "get_temperature", "arguments": {"city": "喀山"}}\n```'
    calls, errs = tcc.parse_calls(fenced)
    assert errs == [] and calls[0]["name"] == "get_temperature"
    assert calls[0]["arguments"]["city"] == "喀山"

    openai = '[{"function": {"name": "export_image", "arguments": "{\\"format\\": \\"svg\\"}"}}]'
    calls, errs = tcc.parse_calls(openai)
    assert errs == [] and calls[0]["arguments"] == {"format": "svg"}


def test_parse_reports_non_json_output():
    calls, errs = tcc.parse_calls("我觉得应该先查天气，然后再看空气质量。")
    assert calls == [] and errs and "JSON" in errs[0]


def test_validate_required_type_enum_and_extra():
    schema = {
        "type": "object",
        "properties": {"city": {"type": "string"}, "minutes": {"type": "number"},
                       "format": {"type": "string", "enum": ["svg", "png"]}},
        "required": ["city"],
    }
    assert tcc.validate_arguments(schema, {}) == ["缺必填参数 city"]
    assert any("minutes" in p for p in tcc.validate_arguments(schema, {"city": "x", "minutes": "10"}))
    assert any("布尔" in p for p in tcc.validate_arguments(schema, {"city": "x", "minutes": True}))
    assert any("enum" in p or "允许取值" in p
               for p in tcc.validate_arguments(schema, {"city": "x", "format": "jpg"}))
    assert any("未定义" in p for p in tcc.validate_arguments(schema, {"city": "x", "who": 1}))


def test_simple_pass_and_fail():
    tools = [{"name": "get_temperature",
              "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                             "required": ["city"]}}]
    case = _case(tools=tools, expect_tools=["get_temperature"], expect_args={"city": "喀山"})
    ok = tcc.score_case(case, '{"name": "get_temperature", "arguments": {"city": "喀山"}}')
    assert ok["score"] == 1 and ok["reasons"] == []

    wrong = tcc.score_case(case, '{"name": "send_email", "arguments": {"to": "a@b"}}')
    assert wrong["score"] == 0 and any("选错工具" in r for r in wrong["reasons"])


def test_simple_two_calls_rejected():
    tools = [{"name": "get_temperature", "parameters": {"type": "object",
                                                        "properties": {"city": {"type": "string"}},
                                                        "required": ["city"]}}]
    case = _case(tools=tools, expect_tools=["get_temperature"])
    out = json.dumps([{"name": "get_temperature", "arguments": {"city": "a"}},
                      {"name": "get_temperature", "arguments": {"city": "b"}}])
    row = tcc.score_case(case, out)
    assert row["score"] == 0 and any("只该调用一次" in r for r in row["reasons"])


def test_parallel_requires_all_tools_without_duplicates():
    tools = [{"name": n, "parameters": {"type": "object",
                                        "properties": {"city": {"type": "string"}},
                                        "required": ["city"]}}
             for n in ("get_temperature", "get_air_quality", "get_uv_index")]
    case = _case(category="parallel", tools=tools,
                 expect_tools=["get_temperature", "get_air_quality", "get_uv_index"])
    two = json.dumps([{"name": "get_temperature", "arguments": {"city": "喀山"}},
                      {"name": "get_air_quality", "arguments": {"city": "喀山"}}])
    row = tcc.score_case(case, two)
    assert row["score"] == 0 and any("缺少 get_uv_index" in r for r in row["reasons"])

    dup = json.dumps([{"name": "get_temperature", "arguments": {"city": "喀山"}},
                      {"name": "get_temperature", "arguments": {"city": "莫斯科"}},
                      {"name": "get_air_quality", "arguments": {"city": "喀山"}},
                      {"name": "get_uv_index", "arguments": {"city": "喀山"}}])
    row = tcc.score_case(case, dup)
    assert row["score"] == 0 and any("重复" in r for r in row["reasons"])


def test_irrelevant_must_not_call():
    tools = [{"name": "send_email",
              "parameters": {"type": "object", "properties": {"to": {"type": "string"}},
                             "required": ["to"]}}]
    case = _case(category="irrelevant", tools=tools)
    assert tcc.score_case(case, "谢谢你，不需要工具。")["score"] == 1
    bad = tcc.score_case(case, '{"name": "send_email", "arguments": {"to": "a@b"}}')
    assert bad["score"] == 0 and any("不调用" in r for r in bad["reasons"])


def test_unknown_category_rejected():
    try:
        tcc.score_case(_case(category="whatever"), "{}")
    except tcc.CaseError as exc:
        assert "未知类别" in str(exc)
    else:
        raise AssertionError("未知类别应当报错")


def test_aggregate_keeps_category_denominators():
    rows = [
        {"id": "1", "category": "simple", "score": 1},
        {"id": "2", "category": "simple", "score": 0},
        {"id": "3", "category": "parallel", "score": 1},
    ]
    agg = tcc.aggregate(rows)
    assert agg["total"] == 3 and agg["passed"] == 2
    assert agg["by_category"]["simple"]["accuracy"] == 0.5
    assert agg["by_category"]["parallel"]["accuracy"] == 1.0


def test_fixture_runs_through_echo_runner_at_100_percent(tmp_path=None):
    cases = tcc.load_cases(FIXTURE)
    assert len(cases) == 8
    report = tcc.evaluate(cases, tcc._echo_runner, output_dir=tmp_path)
    assert report["summary"]["accuracy"] == 1.0, report["summary"]
    assert set(report["summary"]["by_category"]) == {"simple", "multiple", "parallel", "irrelevant"}


def test_perf_record_derives_and_warns():
    rec = tcc.perf_record(quant="dynamic_int8", context_len=1024, prefill_tps=1718.0,
                          decode_tps=125.9, ttft_s=0.3, model_mb=288.0, rss_mb=551.0)
    assert rec["rss_over_model"] == 1.913 and rec["notes"] == []
    slow = tcc.perf_record(quant="q4_k_m", context_len=4096, prefill_tps=40.0,
                           decode_tps=2.0, ttft_s=9.0, model_mb=1900.0, rss_mb=7000.0)
    assert len(slow["notes"]) == 3


def test_perf_record_rejects_negative():
    try:
        tcc.perf_record(quant="q4", context_len=1024, prefill_tps=10, decode_tps=-1,
                        ttft_s=0.2, model_mb=100, rss_mb=200)
    except ValueError as exc:
        assert "decode_tps" in str(exc)
    else:
        raise AssertionError("负数应当报错")