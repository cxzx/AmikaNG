# -*- coding: utf-8 -*-
"""0.33.0 把救援内核并入超模型：SuperMultimodal 统一暴露救援状态、自检、计划与受控修复。"""
from __future__ import annotations

from typing import Any, Optional

from . import rescue


def rescue_kernel_status(config: Optional[dict] = None) -> dict[str, Any]:
    st = rescue.rescue_status(config or {})
    try:
        from . import survival, hostguard
        st["survival"] = survival.survival_assess(config) if hasattr(survival, "survival_assess") else {"module": "loaded"}
        st["hostguard"] = hostguard.posture(config) if hasattr(hostguard, "posture") else {"module": "loaded"}
    except Exception as exc:
        st["guard_note"] = f"guard status unavailable: {type(exc).__name__}: {exc}"
    st["integrated_in"] = "SuperMultimodal"
    st["mode"] = "defensive-recovery-only"
    return st


def rescue_kernel_plan() -> dict[str, Any]:
    p = rescue.rescue_plan()
    p["integrated_in"] = "SuperMultimodal"
    p["tools"] = ["rescue_status", "rescue_plan", "rescue_build_initramfs", "rescue_repair_boot(需确认)"]
    return p


def rescue_kernel_action(action: str, args: Optional[dict] = None, *, confirm: bool = False,
                         allow_dangerous: bool = False, config: Optional[dict] = None) -> dict[str, Any]:
    a = str(action or "status").lower(); kw = dict(args or {})
    if a in ("status", "check"):
        return {"ok": True, "action": a, "status": rescue_kernel_status(config)}
    if a == "plan":
        return {"ok": True, "action": a, "plan": rescue_kernel_plan()}
    if a == "build-initramfs":
        out = rescue.build_initramfs(config or {}, output=kw.get("output"))
        return {"ok": True, "action": a, "result": out}
    if a in ("repair-boot", "install-boot", "fsck", "repair"):
        if not (confirm and allow_dangerous):
            return {"ok": False, "needs_confirm": True, "action": a,
                    "error": "会修改引导/文件系统，必须由宿主显式 confirm + allow_dangerous"}
        return {"ok": False, "action": a, "error": "该动作需在独立救援环境执行：请从 AmikaNG Rescue 启动后运行 rescue 命令；超模型只负责诊断与生成计划，不在运行中的宿主机静默改引导"}
    return {"ok": False, "error": f"未知救援动作: {action}", "allowed": ["status", "check", "plan", "build-initramfs", "repair-boot(需确认)"]}


def attach_to_superbody(sb) -> dict[str, Any]:
    """给 SuperMultimodal 实例绑定救援方法（类方法为主，这里做兼容校验）。"""
    st = rescue_kernel_status(getattr(sb, "config", None) or {})
    if hasattr(sb, "_rescue_attached"):
        sb._rescue_attached = st
    return st