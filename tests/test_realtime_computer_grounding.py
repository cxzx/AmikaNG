# -*- coding: utf-8 -*-
"""实时时间/天气 grounding 与自然语言电脑操作路由的回归测试。"""
from __future__ import annotations

import time
from pathlib import Path

from amika_ng.selfmodel import realtime
from amika_ng.selfmodel.backend import SelfModelBackend


def test_time_answer_uses_system_clock():
    r = realtime.answer_grounded("现在几点了？")
    assert r and r["ok"] and r["kind"] == "time"
    assert "现在是" in r["text"] and "星期" in r["text"]


def test_weather_query_uses_public_api_and_no_fabrication(monkeypatch):
    def fake_http(url, timeout=8.0, retries=2):
        assert "api.open-meteo.com" in url
        return {
            "current": {"time": "2026-12-30T09:30", "temperature_2m": -8.0,
                        "apparent_temperature": -13.0, "relative_humidity_2m": 85,
                        "weather_code": 71, "wind_speed_10m": 13.4},
            "daily": {"temperature_2m_max": [-5.9], "temperature_2m_min": [-8.0]},
        }

    monkeypatch.setattr(realtime, "_http_json", fake_http)
    r = realtime.answer_grounded("喀山今天天气怎么样？")
    assert r and r["ok"] and r["kind"] == "weather"
    assert "-8.0" in r["text"] and "小雪" in r["text"] and "喀山" in r["text"]

    def boom(url, timeout=8.0, retries=2):
        raise RuntimeError("SSL EOF")

    monkeypatch.setattr(realtime, "_http_json", boom)
    bad = realtime.weather_query("莫斯科")
    assert bad["ok"] is False and "不会编造" in bad["text"]


def test_realtime_does_not_hijack_translation_or_tool_selection():
    assert realtime.detect_intent("把“今天天气很好”翻译成俄语") is None
    assert realtime.detect_intent("请根据用户需求选择最合适的能力：查询某个城市今天的天气。只输出工具调用 JSON。") is None
    assert realtime.detect_intent("喀山今天天气怎么样？") == "weather"
    assert realtime.detect_intent("现在几点了？") == "time"


def _fake_backend():
    b = SelfModelBackend.__new__(SelfModelBackend)
    b.name = "amika"
    b.config = {"realtime_tools": True, "computer_use": True}
    b.model_id = "amika-tiny-1"
    b._lock = __import__("threading").RLock()
    b._model = None
    b._tok = None
    b._load_error = None
    b._loaded_at = None
    b._stats = {"requests": 0, "errors": 0, "generated_tokens": 0, "last_latency_ms": 0.0, "last_logprob": None}
    b._ensure_loaded = lambda: None
    return b


def test_backend_routes_time_and_computer_plan(monkeypatch):
    b = _fake_backend()
    r = b.answer("现在几点了？")
    assert r.get("grounding", {}).get("kind") == "time"
    plan = b.answer("点击 500 500；输入 你好", computer_execute=False)
    assert plan.get("computer_use", {}).get("executed") is False
    assert "电脑操作计划" in plan["text"] and "点击" in plan["text"]
    # 高风险/启动应用即使 execute=True 也必须等批准
    blocked = b.answer("打开记事本", computer_execute=True, computer_approved=False)
    assert any(a.get("status") == "blocked" for a in blocked.get("computer_use", {}).get("actions", []))


def test_backend_writes_compilable_code():
    b = _fake_backend()
    r = b.answer("写一个冒泡排序的Python函数")
    assert r.get("coding_tool") == "selfcode.compose_code"
    assert "```python" in r["text"] and "def bubble_sort" in r["text"]
    compile(r["code"]["source"], "<generated>", "exec")
    assert "def fibonacci" in b.answer("用Python写一个斐波那契函数")["code"]["source"]
