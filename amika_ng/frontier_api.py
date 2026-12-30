# -*- coding: utf-8 -*-
"""0.33.0 前沿能力的扁平函数入口（供能力中枢 JSON 工具调用）。"""
from __future__ import annotations

from typing import Any, Optional

from .frontier_agents import PanelServer, PhoneGateway
from .frontier_office import OpenFuseRunner
from .frontier_agents import _lan_ip, PANEL_PORT


def phone_classify(app: str = "", action: str = "", target: str = "") -> dict[str, Any]:
    return PhoneGateway(dry_run=True).classify(app, action, target)


def phone_propose(app: str = "", action: str = "", target: str = "", args: Optional[dict] = None) -> dict[str, Any]:
    return PhoneGateway(dry_run=True).propose(app, action, target, args)


def lan_panel(start: bool = False, port: int = PANEL_PORT, name: str = "AmikaNG") -> dict[str, Any]:
    if not start:
        return {"ok": True, "running": False, "host": _lan_ip(), "port": port,
                "url": f"http://{_lan_ip()}:{port}/", "hint": "start=True 启动局域网面板；任何带浏览器设备可打开"}
    srv = PanelServer(name=name, port=port)
    info = srv.start()
    info["note"] = "服务器在本进程后台线程运行；调用方保留 srv 引用可 stop()"
    return info


def openfuse_run(goal: str, steps: Optional[list[dict]] = None) -> dict[str, Any]:
    """演示型个人 Agent 循环：无外部工具时用 echo/time 安全步骤证明队列/断点/接管机制。"""
    import time as _t
    runner = OpenFuseRunner({"echo": lambda **kw: kw.get("text", ""), "time": lambda **kw: _t.strftime("%H:%M:%S")})
    runner.add_task(goal, steps=steps or [{"tool": "time"}, {"tool": "echo", "args": {"text": f"完成: {goal}"}}])
    return runner.run_next()


def computer_use(text: str = "", execute: bool = False, approved: bool = False) -> dict[str, Any]:
    """自然语言电脑操作入口：点击/双击/右键/拖动/滚动/输入/按键/打开/等待/停止。

    默认预演（execute=False）；真实输入需显式 execute=True；打开应用或高风险动作需 approved=True。
    """
    from .frontier_agents import run_screen_agent
    return run_screen_agent(text, execute=bool(execute), approved=bool(approved))
