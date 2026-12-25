# -*- coding: utf-8 -*-
"""T244 记忆反事实分叉沙盘行为测试。"""

import importlib.util
from pathlib import Path

import pytest

_MOD_PATH = Path(__file__).resolve().parents[1] / "experiments" / "memory_counterfactual.py"
_spec = importlib.util.spec_from_file_location("memory_counterfactual", _MOD_PATH)
mcf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mcf)


def _base():
    return {"city": "杭州", "preference": "安静", "history": ["a", "b"]}


def test_two_overrides_produce_two_independent_branches():
    result = mcf.run_counterfactual(
        _base(),
        "我在哪？",
        {"city": "苏州"},
        {"city": "成都"},
    )
    assert result["differs"] is True
    assert result["branches_isolated"] is True
    assert result["base_memory_unchanged"] is True
    assert "苏州" in result["answer_a"]
    assert "成都" in result["answer_b"]


def test_base_memory_is_not_mutated_by_overrides():
    base = _base()
    snapshot = dict(base)
    mcf.run_counterfactual(base, "q", {"city": "苏州"}, {"city": "成都"})
    assert base == snapshot
    assert base["city"] == "杭州"


def test_identical_overrides_mean_no_answer_difference():
    result = mcf.run_counterfactual(
        _base(),
        "q",
        {"city": "苏州"},
        {"city": "苏州"},
    )
    assert result["differs"] is False
    assert result["branches_isolated"] is True


def test_default_answer_fn_runs_without_model_service():
    result = mcf.run_counterfactual(
        _base(),
        "q",
        {"city": "苏州"},
        {"city": "成都"},
    )
    assert "[记忆上下文]" in result["answer_a"]
    assert "[用户问题]" in result["answer_a"]


def test_custom_answer_fn_is_injected():
    calls = []

    def fake_ctx(context):
        calls.append(context)
        return "MOCK:" + ("A" if "苏州" in context else "B")

    result = mcf.run_counterfactual(
        _base(),
        "q",
        {"city": "苏州"},
        {"city": "成都"},
        answer_fn=fake_ctx,
    )
    assert len(calls) == 2
    assert result["answer_a"] == "MOCK:A"
    assert result["answer_b"] == "MOCK:B"
