# -*- coding: utf-8 -*-
"""Agent 注册表新增工具：写代码、实时天气、电脑操作。"""
from __future__ import annotations

from amika_ng.agent import build_registry


def test_agent_registry_exposes_code_weather_computer_tools():
    reg = build_registry({"agent": {"workspace": "data/agent_workspace"}})
    names = set(reg.names())
    assert {"write_code", "weather_now", "computer_use"} <= names
    c = reg.get("write_code").handler({"task": "写一个冒泡排序", "language": "python"})
    assert c["ok"] and "def bubble_sort" in c["code"]
    compile(c["code"], "<agent-write-code>", "exec")
    plan = reg.get("computer_use").handler({"text": "点击 500 500；输入 hi", "execute": False})
    assert plan["ok"] and plan["executed"] is False
    assert [a["status"] for a in plan["actions"]] == ["planned", "planned"]
