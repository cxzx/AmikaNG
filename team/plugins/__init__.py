"""青龙研发组插件层：注册表 + 日志 + 统一入口。

对齐 Agents Anywhere 的 beta 插件清单，落成队内可执行的东西：
  oar_subagent  OAR 子智能体   —— 拆分派给一次性子智能体（不进花名册）
  host          主机           —— 决定工具调用落在哪台机器执行
  im_bot        IM 机器人      —— 日报/告警/待决策推到飞书群
  sidechat      侧边对话       —— 从某条产出开分支继续问，结论可回收
  websearch     网页搜索与获取 —— 真实联网搜索 + 抓正文

设计约束（和队内其它模块一致）：
  · 只读本地配置，密钥类字段为空就不启用该 provider，绝不内置任何 token；
  · 所有动作写 journal，出问题可追溯；
  · 没有网络/没有权限时明确报错，不静默降级成假结果。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent.parent
REGISTRY = Path(__file__).resolve().parent / "registry.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def journal(event: str, **kw) -> None:
    """写团队日志（与 orchestrator 同一条 jsonl，字段风格保持一致）。"""
    row = {"ts": _now(), "event": "plugin_" + event}
    row.update({k: v for k, v in kw.items() if v is not None})
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        with JOURNAL.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001  日志失败不影响主流程
        pass


def load() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def save(reg: dict) -> None:
    reg["updated"] = time.strftime("%Y-%m-%d")
    REGISTRY.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def get(name: str) -> dict:
    reg = load()
    p = (reg.get("plugins") or {}).get(name)
    if not p:
        raise KeyError(f"没有这个插件：{name}")
    return p


def cfg(name: str) -> dict:
    return dict(get(name).get("config") or {})


def enabled(name: str) -> bool:
    try:
        return bool(get(name).get("enabled"))
    except KeyError:
        return False


def set_enabled(name: str, val: bool) -> None:
    reg = load()
    reg["plugins"][name]["enabled"] = bool(val)
    save(reg)
    journal("toggle", plugin=name, enabled=bool(val))


def status() -> list[dict]:
    reg = load()
    out = []
    for key, p in (reg.get("plugins") or {}).items():
        out.append({
            "key": key,
            "name": p.get("name"),
            "enabled": bool(p.get("enabled")),
            "experimental": bool(p.get("experimental")),
            "desc": p.get("desc", ""),
        })
    return out