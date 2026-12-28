# -*- coding: utf-8 -*-
"""Copilot 直连通道工具调用桥接测试（离线，不访问网络）。"""
from __future__ import annotations

import json

from amika_ng.backends import copilot_direct as cd


TOOLS = [{
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "查询城市天气",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    },
}]


def _backend(monkeypatch, reply: str, tmp_path):
    b = cd.CopilotDirectBackend(cfg={}, root=tmp_path)
    monkeypatch.setattr(b, "_run", lambda prompt, **kw: reply)
    return b


def test_flatten_messages_keeps_tool_calls_and_results():
    prompt = cd.flatten_messages([
        {"role": "user", "content": "查北京天气"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_1", "type": "function",
             "function": {"name": "get_weather", "arguments": '{"city":"北京"}'}}]},
        {"role": "tool", "tool_call_id": "call_1", "name": "get_weather", "content": "晴 5℃"},
    ])
    assert "get_weather" in prompt and "北京" in prompt
    assert "工具结果" in prompt and "晴 5℃" in prompt


def test_inject_tool_prompt_and_parse_variants():
    p, names = cd._inject_tool_prompt("用户问题", TOOLS)
    assert "get_weather" in p and "tool_calls" in p and names == {"get_weather"}
    fenced = '```json\n{"tool_calls":[{"name":"get_weather","arguments":{"city":"北京"}}]}\n```'
    calls = cd.parse_tool_calls(fenced, TOOLS)
    assert len(calls) == 1
    assert calls[0]["type"] == "function" and calls[0]["function"]["name"] == "get_weather"
    assert json.loads(calls[0]["function"]["arguments"]) == {"city": "北京"}
    # 未知工具/普通文本不伪造
    assert cd.parse_tool_calls('{"tool_calls":[{"name":"rm_rf","arguments":{}}]}', TOOLS) == []
    assert cd.parse_tool_calls("普通回答", TOOLS) == []


def test_chat_returns_openai_tool_calls(monkeypatch, tmp_path):
    reply = '{"tool_calls":[{"name":"get_weather","arguments":{"city":"北京"}}]}'
    b = _backend(monkeypatch, reply, tmp_path)
    res = b.chat([{"role": "user", "content": "查北京天气"}], tools=TOOLS)
    assert res.finish_reason == "tool_calls" and res.content == ""
    msg = res.raw["choices"][0]["message"]
    assert msg["tool_calls"][0]["function"]["name"] == "get_weather"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"city": "北京"}


def test_stream_chat_emits_tool_calls(monkeypatch, tmp_path):
    reply = '{"name":"get_weather","arguments":{"city":"上海"}}'
    b = _backend(monkeypatch, reply, tmp_path)
    chunks = list(b.stream_chat([{"role": "user", "content": "查上海天气"}], tools=TOOLS))
    calls = [c for c in chunks if c.tool_calls]
    assert calls and calls[0].tool_calls[0]["function"]["name"] == "get_weather"
    assert chunks[-1].done and chunks[-1].finish_reason == "tool_calls"


def test_chat_plain_text_unchanged(monkeypatch, tmp_path):
    b = _backend(monkeypatch, "正常", tmp_path)
    res = b.chat([{"role": "user", "content": "只说正常"}], tools=TOOLS)
    assert res.finish_reason == "stop" and res.content == "正常"
    chunks = list(b.stream_chat([{"role": "user", "content": "只说正常"}], tools=TOOLS))
    assert any(c.delta == "正常" for c in chunks) and chunks[-1].finish_reason == "stop"