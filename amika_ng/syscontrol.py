"""Amika 系统控制中心（0.21.0）：让 AmikaNG 能控制电脑、操作操作系统。

纯 Python 标准库、跨平台（Windows / macOS / Linux 全发行版），自研封装常见系统操作：
  * info            — 操作系统 / CPU / 内存 / 磁盘 / 网络 / 屏幕信息
  * list_processes  — 查看正在运行的进程
  * kill_process    — 结束进程（必须 confirm=true）
  * run_command     — 执行系统命令（默认关闭，config.system_control.allow_shell=true 且 confirm=true）
  * open            — 打开文件 / 目录 / 网址（复用 localapps）
  * launch          — 启动已安装应用（复用 localapps）
  * clipboard       — 读取 / 写入系统剪贴板
  * volume          — 音量查询/设置/静音/加减（Linux amixer/pactl、macOS osascript、Windows 多媒体键）
  * brightness      — 屏幕亮度查询/设置（Windows WMI、Linux sysfs/backlight）
  * power           — 锁屏/睡眠/休眠/关机/重启/注销（破坏性操作必须 confirm=true）
  * service         — 查询/启停系统服务（改动服务状态必须 confirm=true）

安全：危险操作默认双重校验（配置开关 + confirm=true）；支持 dry_run 只返回将执行的命令。
"""
from __future__ import annotations
from . import selfwin

import csv
import getpass
import io
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

ACTIONS = (
    "info", "list_processes", "kill_process", "run_command", "open", "launch",
    "clipboard", "volume", "brightness", "power", "service",
)
_ALIASES = {
    "系统信息": "info", "info": "info", "状态": "info",
    "进程": "list_processes", "processes": "list_processes", "ps": "list_processes",
    "结束进程": "kill_process", "kill": "kill_process",
    "命令": "run_command", "shell": "run_command", "exec": "run_command", "run": "run_command",
    "打开": "open", "open": "open", "启动": "launch", "launch": "launch", "start": "launch",
    "剪贴板": "clipboard", "clipboard": "clipboard", "clip": "clipboard",
    "音量": "volume", "volume": "volume",
    "亮度": "brightness", "brightness": "brightness",
    "电源": "power", "power": "power", "锁屏": "power", "关机": "power", "重启": "power", "睡眠": "power",
    "服务": "service", "service": "service",
}


class SystemControlError(Exception):
    pass


def control_cfg(config: Optional[dict] = None) -> dict:
    base = {
        "enabled": True,
        "allow_shell": False,
        "allow_power": True,
        "allow_process_kill": True,
        "command_timeout_s": 30.0,
        "max_output_chars": 6000,
    }
    sc = (config or {}).get("system_control") if isinstance(config, dict) else None
    if isinstance(sc, dict):
        base.update({k: v for k, v in sc.items() if k in base})
    return base


def _run(cmd, *, timeout: float = 15.0, shell: bool = False, input_text: Optional[str] = None,
         cwd: Optional[str] = None) -> dict:
    """运行系统命令，返回 {ok, returncode, stdout, stderr, cmd}，不抛异常。"""
    kwargs: dict = {}
    if IS_WIN and not shell:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd, shell=shell, input=input_text, cwd=cwd, capture_output=True,
            timeout=timeout, text=True, encoding="utf-8", errors="replace", **kwargs,
        )
        return {"ok": proc.returncode == 0, "returncode": proc.returncode,
                "stdout": proc.stdout or "", "stderr": proc.stderr or "",
                "cmd": cmd if isinstance(cmd, str) else " ".join(str(x) for x in cmd)}
    except FileNotFoundError as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc), "cmd": str(cmd)}
    except subprocess.TimeoutExpired as exc:
        return {"ok": False, "returncode": -2, "stdout": str(exc.stdout or ""),
                "stderr": "命令执行超时", "cmd": str(cmd)}
    except Exception as exc:
        return {"ok": False, "returncode": -3, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}", "cmd": str(cmd)}


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def _powershell(script: str, timeout: float = 20.0, input_text: Optional[str] = None) -> dict:
    exe = _which("powershell") or _which("pwsh") or "powershell"
    return _run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                timeout=timeout, input_text=input_text)


def _clamp(val, lo, hi):
    try:
        return max(lo, min(hi, int(float(val))))
    except Exception:
        return lo


# ---------------------------------------------------------------------------- 系统信息
def system_info() -> dict:
    info: dict = {
        "os": platform.system(), "release": platform.release(), "version": platform.version(),
        "platform": platform.platform(), "node": platform.node(), "arch": platform.machine(),
        "processor": platform.processor(), "python": platform.python_version(),
        "user": getpass.getuser(), "home": str(Path.home()), "cwd": os.getcwd(),
        "cpu_count": os.cpu_count() or 1, "pid": os.getpid(),
        "admin": None, "uptime_s": None, "memory": {}, "disks": [], "addresses": [], "screen": {},
    }
    try:
        if IS_WIN:
            try:
                info["admin"] = bool(selfwin.d("shell32").IsUserAnAdmin())
            except Exception:
                pass
        else:
            info["admin"] = (os.geteuid() == 0) if hasattr(os, "geteuid") else None
    except Exception:
        pass
    # 内存
    try:
        from .hardware import detect_ram_mb
        total, avail = detect_ram_mb()
        info["memory"] = {"total_mb": round(float(total or 0), 1), "available_mb": round(float(avail or 0), 1)}
    except Exception:
        try:
            import psutil  # type: ignore
            vm = psutil.virtual_memory()
            info["memory"] = {"total_mb": round(vm.total / 1048576, 1), "available_mb": round(vm.available / 1048576, 1)}
        except Exception:
            info["memory"] = {}
    # 运行时长
    try:
        uptime = None
        if IS_LINUX:
            with open("/proc/uptime", "r", encoding="utf-8") as fh:
                uptime = float(fh.read().split()[0])
        elif IS_MAC:
            r = _run(["sysctl", "-n", "kern.boottime"], timeout=5)
            if r["ok"] and "sec" in r["stdout"]:
                part = r["stdout"].split("sec")[0].split("=")[-1].strip().strip(",")
                uptime = max(0.0, time.time() - float(part))
        elif IS_WIN:
            r = _powershell("(Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime | "
                            "[int]$_.TotalSeconds", timeout=10)
            if r["ok"]:
                uptime = float(r["stdout"].strip().splitlines()[-1] or 0)
        info["uptime_s"] = round(uptime, 1) if uptime is not None else None
    except Exception:
        pass
    # 磁盘
    try:
        from .storage import probe_disks
        info["disks"] = [{"root": d.get("root"), "total_gb": d.get("total_gb"), "free_gb": d.get("free_gb"),
                          "used_pct": d.get("used_pct")} for d in probe_disks(check_writable=True)]
    except Exception:
        pass
    # 网络地址
    try:
        addrs = set()
        host = socket.gethostname()
        for fam, _, _, _, sockaddr in socket.getaddrinfo(host, None):
            if fam in (socket.AF_INET, socket.AF_INET6):
                addrs.add(sockaddr[0])
        info["addresses"] = sorted(addrs)[:10]
    except Exception:
        pass
    # 屏幕分辨率
    try:
        screen = {}
        if IS_WIN:
            u = selfwin.d("user32")
            screen = {"width": int(u.GetSystemMetrics(0)), "height": int(u.GetSystemMetrics(1))}
        elif IS_LINUX and _which("xrandr"):
            r = _run(["xrandr", "--current"], timeout=5)
            import re
            m = re.search(r"current\s+(\d+)\s*x\s*(\d+)", r.get("stdout") or "")
            if m:
                screen = {"width": int(m.group(1)), "height": int(m.group(2))}
        info["screen"] = screen
    except Exception:
        pass
    return info


# ---------------------------------------------------------------------------- 进程
def list_processes(limit: int = 30, sort: str = "cpu") -> dict:
    limit = _clamp(limit, 1, 200)
    rows: list[dict] = []
    if IS_WIN:
        r = _run(["tasklist", "/FO", "CSV", "/NH"], timeout=15)
        if r["ok"]:
            for row in csv.reader(io.StringIO(r["stdout"])):
                if len(row) < 5:
                    continue
                mem_kb = 0
                try:
                    mem_kb = int("".join(ch for ch in row[4] if ch.isdigit()))
                except Exception:
                    pass
                try:
                    pid = int(row[1])
                except Exception:
                    continue
                rows.append({"name": row[0], "pid": pid, "session": row[2], "memory_mb": round(mem_kb / 1024, 1),
                             "cpu": None})
            if sort == "mem":
                rows.sort(key=lambda x: x.get("memory_mb") or 0, reverse=True)
            elif sort == "name":
                rows.sort(key=lambda x: str(x.get("name") or "").lower())
        return {"ok": bool(rows) or r["ok"], "platform": "windows", "processes": rows[:limit],
                "total": len(rows), "error": None if (rows or r["ok"]) else r.get("stderr")}
    # POSIX
    r = _run(["ps", "-eo", "pid,comm,pcpu,pmem,rss", "--sort=-pcpu"], timeout=10)
    if not r["ok"] or not r["stdout"].strip():
        r = _run(["ps", "-eo", "pid,comm,pcpu,pmem,rss"], timeout=10)
    if r["ok"]:
        lines = [ln.strip() for ln in r["stdout"].splitlines() if ln.strip()]
        for ln in lines[1:]:
            parts = ln.split(None, 4)
            if len(parts) < 5:
                continue
            try:
                rows.append({"pid": int(parts[0]), "name": parts[1], "cpu": float(parts[2]),
                             "mem_pct": float(parts[3]), "memory_mb": round(int(parts[4]) / 1024, 1)})
            except Exception:
                continue
        if sort == "mem":
            rows.sort(key=lambda x: x.get("memory_mb") or 0, reverse=True)
        elif sort == "name":
            rows.sort(key=lambda x: str(x.get("name") or "").lower())
        else:
            rows.sort(key=lambda x: x.get("cpu") or 0, reverse=True)
    return {"ok": r["ok"], "platform": platform.system().lower(), "processes": rows[:limit],
            "total": len(rows), "error": None if r["ok"] else r.get("stderr")}


def kill_process(pid, *, force: bool = False, confirm: bool = False, config: Optional[dict] = None,
                 dry_run: bool = False) -> dict:
    cfg = control_cfg(config)
    if not cfg.get("allow_process_kill", True):
        return {"ok": False, "error": "配置已禁止结束进程（system_control.allow_process_kill=false）"}
    if confirm is not True:
        return {"ok": False, "error": "结束进程属于危险操作，必须显式传 confirm=true"}
    try:
        pid_i = int(pid)
    except Exception:
        return {"ok": False, "error": "pid 无效"}
    if pid_i <= 0:
        return {"ok": False, "error": "pid 必须为正整数"}
    if pid_i == os.getpid():
        return {"ok": False, "error": "拒绝结束 AmikaNG 自身进程"}
    if IS_WIN:
        cmd = ["taskkill", "/PID", str(pid_i), "/T"] + (["/F"] if force else [])
        if dry_run:
            return {"ok": True, "dry_run": True, "action": "kill_process", "pid": pid_i, "cmd": cmd}
        r = _run(cmd, timeout=15)
    else:
        sig = signal.SIGKILL if force else signal.SIGTERM
        if dry_run:
            return {"ok": True, "dry_run": True, "action": "kill_process", "pid": pid_i,
                    "cmd": f"kill -{int(sig)} {pid_i}"}
        try:
            os.kill(pid_i, sig)
            r = {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        except Exception as exc:
            r = {"ok": False, "returncode": -1, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}
    return {"ok": r["ok"], "action": "kill_process", "pid": pid_i, "force": bool(force),
            "stdout": r.get("stdout", "")[:500], "stderr": r.get("stderr", "")[:500]}


# ---------------------------------------------------------------------------- 命令
def run_command(command: str, *, confirm: bool = False, timeout_s: Optional[float] = None,
                cwd: Optional[str] = None, config: Optional[dict] = None, dry_run: bool = False) -> dict:
    cfg = control_cfg(config)
    cmd = str(command or "").strip()
    if not cmd:
        return {"ok": False, "error": "command 为空"}
    if not cfg.get("allow_shell", False):
        return {"ok": False, "error": "执行系统命令默认关闭；请在 config.json 设置 system_control.allow_shell=true",
                "hint": "也可以使用受限动作：open / launch / info / list_processes / clipboard / volume / brightness / power"}
    if confirm is not True:
        return {"ok": False, "error": "执行系统命令需要显式 confirm=true"}
    timeout = min(600.0, max(1.0, float(timeout_s or cfg.get("command_timeout_s") or 30.0)))
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "run_command", "command": cmd, "timeout_s": timeout}
    r = _run(cmd, shell=True, timeout=timeout, cwd=cwd)
    max_chars = int(cfg.get("max_output_chars") or 6000)
    return {"ok": r["ok"], "action": "run_command", "command": cmd, "returncode": r["returncode"],
            "stdout": (r.get("stdout") or "")[-max_chars:], "stderr": (r.get("stderr") or "")[-max_chars:]}


# ---------------------------------------------------------------------------- 打开/启动
def open_target(target, *, config: Optional[dict] = None, dry_run: bool = False) -> dict:
    t = str(target or "").strip()
    if not t:
        return {"ok": False, "error": "target 为空"}
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "open", "target": t}
    try:
        from . import localapps
        res = localapps.open_target(t, config=config)
        if isinstance(res, dict):
            return {"action": "open", **res}
        return {"ok": True, "action": "open", "target": t, "result": res}
    except Exception:
        pass
    try:
        if IS_WIN:
            os.startfile(t)  # type: ignore[attr-defined]
        elif IS_MAC:
            _run(["open", t], timeout=10)
        else:
            _run(["xdg-open", t], timeout=10)
        return {"ok": True, "action": "open", "target": t}
    except Exception as exc:
        return {"ok": False, "action": "open", "target": t, "error": f"{type(exc).__name__}: {exc}"}


def launch_app(name: str, *, args: Optional[list] = None, files: Optional[list] = None,
               config: Optional[dict] = None, dry_run: bool = False) -> dict:
    name = str(name or "").strip()
    if not name:
        return {"ok": False, "error": "应用名/路径为空"}
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "launch", "name": name, "args": args, "files": files}
    try:
        from . import localapps
        res = localapps.launch_app(name, args=args, files=files, config=config)
        if isinstance(res, dict):
            return {"action": "launch", **res}
        return {"ok": True, "action": "launch", "name": name, "result": res}
    except Exception as exc:
        return {"ok": False, "action": "launch", "name": name, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------- 剪贴板
def clipboard(action: str = "get", text: Optional[str] = None, *, dry_run: bool = False) -> dict:
    act = str(action or "get").strip().lower()
    if act in ("set", "写", "复制", "copy"):
        act = "set"
    elif act in ("get", "读", "读取", "paste"):
        act = "get"
    else:
        return {"ok": False, "error": "clipboard action 仅支持 get / set"}
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "clipboard", "op": act,
                "text_chars": len(text or "") if text is not None else None}
    if act == "set":
        if text is None:
            return {"ok": False, "error": "写入剪贴板需要 text"}
        payload = str(text)
        if IS_WIN:
            r = _powershell("[Console]::InputEncoding=[Text.Encoding]::UTF8; Set-Clipboard -Value ([Console]::In.ReadToEnd())",
                            input_text=payload)
        elif IS_MAC:
            r = _run(["pbcopy"], input_text=payload)
        else:
            if _which("wl-copy"):
                r = _run(["wl-copy"], input_text=payload)
            elif _which("xclip"):
                r = _run(["xclip", "-selection", "clipboard"], input_text=payload)
            elif _which("xsel"):
                r = _run(["xsel", "--clipboard", "--input"], input_text=payload)
            else:
                return {"ok": False, "error": "未找到 wl-copy / xclip / xsel，无法写入剪贴板"}
        return {"ok": r["ok"], "action": "clipboard", "op": "set", "chars": len(payload),
                "error": None if r["ok"] else r.get("stderr")}
    # get
    if IS_WIN:
        r = _powershell("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw")
    elif IS_MAC:
        r = _run(["pbpaste"])
    else:
        if _which("wl-paste"):
            r = _run(["wl-paste", "--no-newline"])
        elif _which("xclip"):
            r = _run(["xclip", "-selection", "clipboard", "-o"])
        elif _which("xsel"):
            r = _run(["xsel", "--clipboard", "--output"])
        else:
            return {"ok": False, "error": "未找到 wl-paste / xclip / xsel，无法读取剪贴板"}
    text_out = (r.get("stdout") or "").rstrip("\r\n")
    return {"ok": r["ok"], "action": "clipboard", "op": "get", "text": text_out,
            "error": None if r["ok"] else r.get("stderr")}


# ---------------------------------------------------------------------------- 音量
def volume(action: str = "get", level=None, *, dry_run: bool = False) -> dict:
    act = str(action or "get").strip().lower()
    alias = {"查": "get", "读": "get", "设": "set", "设置": "set", "静音": "mute", "取消静音": "unmute",
             "加": "up", "增大": "up", "减": "down", "减小": "down"}
    act = alias.get(act, act)
    if act not in ("get", "set", "mute", "unmute", "up", "down"):
        return {"ok": False, "error": "volume action 支持 get/set/mute/unmute/up/down"}
    lvl = _clamp(level, 0, 100) if action in ("set", "设置", "设") or act == "set" else None
    if act == "set" and level is None:
        return {"ok": False, "error": "设置音量需要 level（0-100）"}
    plan = {"action": "volume", "op": act, "level": lvl}
    if dry_run:
        return {"ok": True, "dry_run": True, **plan}
    if IS_WIN:
        # Windows 使用多媒体键（VK_VOLUME_MUTE=0xAD / DOWN=0xAE / UP=0xAF）
        VK_MUTE, VK_DOWN, VK_UP = 0xAD, 0xAE, 0xAF

        def tap(vk, times=1):
            u = selfwin.d("user32")
            for _ in range(times):
                u.keybd_event(vk, 0, 0, 0)
                u.keybd_event(vk, 0, 2, 0)
                time.sleep(0.004)
        if act == "mute":
            tap(VK_MUTE)
            return {"ok": True, **plan}
        if act == "unmute":
            tap(VK_MUTE)
            return {"ok": True, "note": "已发送静音切换键（若原先未静音将变为静音）", **plan}
        if act == "up":
            tap(VK_UP, 2)
            return {"ok": True, **plan}
        if act == "down":
            tap(VK_DOWN, 2)
            return {"ok": True, **plan}
        if act == "set":
            tap(VK_DOWN, 52)          # 先降到最低，再按每格约 2% 上调
            tap(VK_UP, max(0, int(lvl / 2)))
            return {"ok": True, "approx": True, "note": "Windows 通过多媒体键分步调节，实际音量可能有 ±2% 误差", **plan}
        return {"ok": False, "error": "Windows 暂不支持直接读取音量数值，可用 set/up/down/mute", **plan}
    if IS_MAC:
        if act == "get":
            r = _run(["osascript", "-e", "output volume of (get volume settings)"])
            return {"ok": r["ok"], "value": r.get("stdout", "").strip(), **plan}
        if act == "set":
            r = _run(["osascript", "-e", f"set volume output volume {lvl}"])
        elif act == "mute":
            r = _run(["osascript", "-e", "set volume output muted true"])
        elif act == "unmute":
            r = _run(["osascript", "-e", "set volume output muted false"])
        elif act == "up":
            r = _run(["osascript", "-e", "set volume output volume ((output volume of (get volume settings)) + 5)"])
        else:
            r = _run(["osascript", "-e", "set volume output volume ((output volume of (get volume settings)) - 5)"])
        return {"ok": r["ok"], "error": None if r["ok"] else r.get("stderr"), **plan}
    # Linux: pactl -> amixer
    if _which("pactl"):
        if act == "get":
            r = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
            import re
            m = re.search(r"(\d+)%", r.get("stdout") or "")
            mute_r = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
            return {"ok": r["ok"], "value": int(m.group(1)) if m else None,
                    "muted": "yes" in (mute_r.get("stdout") or "").lower(), **plan}
        cmd = {
            "set": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{lvl}%"],
            "mute": ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"],
            "unmute": ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
            "up": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"],
            "down": ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"],
        }[act]
        r = _run(cmd)
        return {"ok": r["ok"], "error": None if r["ok"] else r.get("stderr"), **plan}
    if _which("amixer"):
        if act == "get":
            r = _run(["amixer", "get", "Master"])
            import re
            m = re.search(r"\[(\d+)%\]", r.get("stdout") or "")
            return {"ok": r["ok"], "value": int(m.group(1)) if m else None, **plan}
        arg = {"set": f"{lvl}%", "mute": "mute", "unmute": "unmute", "up": "5%+", "down": "5%-"}[act]
        r = _run(["amixer", "set", "Master", arg])
        return {"ok": r["ok"], "error": None if r["ok"] else r.get("stderr"), **plan}
    return {"ok": False, "error": "未找到 pactl / amixer，无法控制系统音量", **plan}


# ---------------------------------------------------------------------------- 亮度
def _linux_backlight() -> Optional[Path]:
    root = Path("/sys/class/backlight")
    if not root.is_dir():
        return None
    for d in sorted(root.iterdir()):
        if (d / "brightness").is_file() and (d / "max_brightness").is_file():
            return d
    return None


def brightness(action: str = "get", level=None, *, dry_run: bool = False) -> dict:
    act = str(action or "get").strip().lower()
    act = {"查": "get", "读": "get", "设": "set", "设置": "set"}.get(act, act)
    if act not in ("get", "set"):
        return {"ok": False, "error": "brightness action 支持 get / set"}
    lvl = _clamp(level, 0, 100) if act == "set" else None
    if act == "set" and level is None:
        return {"ok": False, "error": "设置亮度需要 level（0-100）"}
    plan = {"action": "brightness", "op": act, "level": lvl}
    if dry_run:
        return {"ok": True, "dry_run": True, **plan}
    if IS_WIN:
        if act == "get":
            r = _powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | "
                            "Select-Object -First 1).CurrentBrightness", timeout=15)
            try:
                return {"ok": r["ok"], "value": int((r.get("stdout") or "").strip().splitlines()[-1]),
                        **plan}
            except Exception:
                return {"ok": False, "error": (r.get("stderr") or "无法读取亮度（可能是外接显示器）")[:300], **plan}
        r = _powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
                        "Select-Object -First 1).WmiSetBrightness(1, %d)" % lvl, timeout=15)
        return {"ok": r["ok"], "error": None if r["ok"] else (r.get("stderr") or "")[:300], **plan}
    if IS_MAC:
        if _which("brightness"):
            if act == "get":
                r = _run(["brightness", "-l"])
            else:
                r = _run(["brightness", f"{lvl / 100.0:.2f}"])
            return {"ok": r["ok"], "value": (r.get("stdout") or "").strip() or None,
                    "error": None if r["ok"] else r.get("stderr"), **plan}
        return {"ok": False, "error": "macOS 调亮度需要安装开源工具 brightness（brew install brightness）", **plan}
    # Linux
    bl = _linux_backlight()
    if bl is None:
        return {"ok": False, "error": "未找到 /sys/class/backlight 背光设备", **plan}
    try:
        cur = int((bl / "brightness").read_text().strip())
        mx = int((bl / "max_brightness").read_text().strip()) or 1
    except Exception as exc:
        return {"ok": False, "error": f"读取背光失败: {exc}", **plan}
    if act == "get":
        return {"ok": True, "value": round(cur * 100.0 / mx), "device": bl.name, **plan}
    val = round(lvl * mx / 100.0)
    try:
        (bl / "brightness").write_text(str(val), encoding="utf-8")
        return {"ok": True, "value": lvl, "device": bl.name, **plan}
    except PermissionError:
        return {"ok": False, "error": "写入背光需要管理员/root 权限", **plan}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", **plan}


# ---------------------------------------------------------------------------- 电源
def _power_command(act: str, delay: int = 0) -> list:
    delay = _clamp(delay, 0, 600)
    if IS_WIN:
        return {
            "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
            "sleep": ["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Application]::SetSuspendState('Suspend',$false,$false)"],
            "hibernate": ["shutdown", "/h"],
            "shutdown": ["shutdown", "/s", "/t", str(delay)],
            "restart": ["shutdown", "/r", "/t", str(delay)],
            "logout": ["shutdown", "/l"],
        }[act] if act != "sleep" else ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
    if IS_MAC:
        script = {
            "lock": 'tell application "System Events" to keystroke "q" using {command down, control down}',
            "sleep": 'tell application "System Events" to sleep',
            "hibernate": 'tell application "System Events" to sleep',
            "shutdown": f'tell application "System Events" to shut down',
            "restart": f'tell application "System Events" to restart',
            "logout": 'tell application "System Events" to log out',
        }[act]
        return ["osascript", "-e", script]
    # Linux
    if act == "lock":
        if _which("loginctl"):
            return ["loginctl", "lock-session"]
        if _which("xdg-screensaver"):
            return ["xdg-screensaver", "lock"]
        return ["gnome-screensaver-command", "-l"]
    if act == "sleep":
        return ["systemctl", "suspend"]
    if act == "hibernate":
        return ["systemctl", "hibernate"]
    if act == "shutdown":
        return ["shutdown", "-h", f"+{delay // 60}" if delay else "now"]
    if act == "restart":
        return ["shutdown", "-r", f"+{delay // 60}" if delay else "now"]
    if act == "logout":
        if _which("loginctl"):
            sid = os.environ.get("XDG_SESSION_ID") or ""
            return ["loginctl", "terminate-session", sid] if sid else ["loginctl", "terminate-user", getpass.getuser()]
        return ["pkill", "-KILL", "-u", getpass.getuser()]
    return ["true"]


def power(action: str, *, confirm: bool = False, delay_s: int = 0, config: Optional[dict] = None,
          dry_run: bool = False) -> dict:
    cfg = control_cfg(config)
    act = str(action or "").strip().lower()
    zh = {"锁屏": "lock", "锁": "lock", "睡眠": "sleep", "休眠": "hibernate", "关机": "shutdown",
          "重启": "restart", "注销": "logout"}
    act = zh.get(act, act)
    if act not in ("lock", "sleep", "hibernate", "shutdown", "restart", "logout"):
        return {"ok": False, "error": "power action 支持 lock/sleep/hibernate/shutdown/restart/logout"}
    if act != "lock":
        if not cfg.get("allow_power", True):
            return {"ok": False, "error": "配置已禁止电源操作（system_control.allow_power=false）"}
        if confirm is not True:
            return {"ok": False, "error": f"{act} 是危险操作，必须显式传 confirm=true"}
    cmd = _power_command(act, delay_s)
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "power", "op": act, "cmd": cmd}
    r = _run(cmd, timeout=15)
    return {"ok": r["ok"], "action": "power", "op": act, "cmd": r.get("cmd"),
            "stderr": (r.get("stderr") or "")[-500:], "error": None if r["ok"] else (r.get("stderr") or "命令失败")}


# ---------------------------------------------------------------------------- 服务
def service(action: str = "list", name: Optional[str] = None, *, confirm: bool = False,
            config: Optional[dict] = None, dry_run: bool = False) -> dict:
    act = str(action or "list").strip().lower()
    zh = {"列表": "list", "查询": "list", "状态": "status", "启动": "start", "停止": "stop", "重启": "restart"}
    act = zh.get(act, act)
    if act not in ("list", "status", "start", "stop", "restart"):
        return {"ok": False, "error": "service action 支持 list/status/start/stop/restart"}
    name = str(name or "").strip()
    if act in ("status", "start", "stop", "restart") and not name:
        return {"ok": False, "error": "需要 service name（服务名）"}
    if act in ("start", "stop", "restart") and confirm is not True:
        return {"ok": False, "error": "变更服务状态必须显式传 confirm=true"}
    cmd: list
    if IS_WIN:
        cmd = {
            "list": ["sc", "query", "state=", "all"],
            "status": ["sc", "query", name],
            "start": ["sc", "start", name],
            "stop": ["sc", "stop", name],
            "restart": ["powershell", "-NoProfile", "-Command", f"Restart-Service -Name '{name}' -Force"],
        }[act]
    elif IS_MAC:
        cmd = {"list": ["launchctl", "list"], "status": ["launchctl", "list", name],
               "start": ["launchctl", "start", name], "stop": ["launchctl", "stop", name],
               "restart": ["launchctl", "stop", name]}[act]
    else:
        cmd = ["systemctl"] + ({"list": ["list-units", "--type=service", "--no-pager"],
                                "status": ["status", "--no-pager", name],
                                "start": ["start", name], "stop": ["stop", name],
                                "restart": ["restart", name]}[act])
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "service", "op": act, "name": name or None, "cmd": cmd}
    r = _run(cmd, timeout=20)
    return {"ok": r["ok"], "action": "service", "op": act, "name": name or None,
            "stdout": (r.get("stdout") or "")[:3000], "stderr": (r.get("stderr") or "")[:1000],
            "error": None if r["ok"] else (r.get("stderr") or "命令执行失败（可能需要管理员权限）")[:500]}


# ---------------------------------------------------------------------------- 统一入口
def perform(action: str, params: Optional[dict] = None, *, config: Optional[dict] = None,
            dry_run: bool = False) -> dict:
    cfg = control_cfg(config)
    if not cfg.get("enabled", True):
        return {"ok": False, "error": "系统控制已在配置中关闭（system_control.enabled=false）"}
    a = _ALIASES.get(str(action or "").strip().lower(), str(action or "").strip().lower())
    p = dict(params or {})
    if a == "info":
        return {"ok": True, **system_info()}
    if a == "list_processes":
        return list_processes(int(p.get("limit") or 30), str(p.get("sort") or "cpu"))
    if a == "kill_process":
        return kill_process(p.get("pid"), force=bool(p.get("force")), confirm=bool(p.get("confirm")),
                            config=config, dry_run=dry_run)
    if a == "run_command":
        return run_command(str(p.get("command") or ""), confirm=bool(p.get("confirm")),
                           timeout_s=p.get("timeout_s"), cwd=p.get("cwd"), config=config, dry_run=dry_run)
    if a == "open":
        return open_target(p.get("target"), config=config, dry_run=dry_run)
    if a == "launch":
        return launch_app(str(p.get("name") or ""), args=p.get("args"), files=p.get("files"),
                          config=config, dry_run=dry_run)
    if a == "clipboard":
        return clipboard(str(p.get("op") or p.get("action") or "get"), p.get("text"), dry_run=dry_run)
    if a == "volume":
        return volume(str(p.get("op") or p.get("action") or "get"), p.get("level"), dry_run=dry_run)
    if a == "brightness":
        return brightness(str(p.get("op") or p.get("action") or "get"), p.get("level"), dry_run=dry_run)
    if a == "power":
        return power(str(p.get("op") or p.get("action") or ""), confirm=bool(p.get("confirm")),
                     delay_s=int(p.get("delay_s") or 0), config=config, dry_run=dry_run)
    if a == "service":
        return service(str(p.get("op") or p.get("action") or "list"), p.get("name"),
                       confirm=bool(p.get("confirm")), config=config, dry_run=dry_run)
    return {"ok": False, "error": f"未知系统控制动作: {action}", "actions": list(ACTIONS)}


def format_result(action: str, res: dict) -> str:
    if not res.get("ok"):
        return f"❌ 系统控制失败：{res.get('error') or res.get('stderr') or '未知错误'}"
    if res.get("dry_run"):
        return f"🧪 [试运行] {action}: {json.dumps(res, ensure_ascii=False, default=str)}"
    if action == "info":
        mem = res.get("memory") or {}
        lines = [
            "【电脑系统信息】",
            f"  系统: {res.get('os')} {res.get('release')} ({res.get('arch')})  主机: {res.get('node')}  用户: {res.get('user')}",
            f"  CPU: {res.get('cpu_count')} 线程  内存: {mem.get('total_mb', '?')} MB（可用 {mem.get('available_mb', '?')} MB）",
        ]
        for d in res.get("disks") or []:
            lines.append(f"  磁盘 {d.get('root')}: 总 {d.get('total_gb')} GB / 剩 {d.get('free_gb')} GB")
        if res.get("addresses"):
            lines.append("  地址: " + "、".join(res["addresses"][:5]))
        up = res.get("uptime_s")
        if up is not None:
            lines.append(f"  已运行: {int(up // 3600)} 小时 {int((up % 3600) // 60)} 分钟")
        return "\n".join(lines)
    if action == "list_processes":
        rows = res.get("processes") or []
        lines = [f"【进程列表】共 {res.get('total', len(rows))} 个，显示前 {len(rows)} 个："]
        for p in rows:
            lines.append(f"  PID {p.get('pid')}  {p.get('name')}  CPU={p.get('cpu')}  内存={p.get('memory_mb')} MB")
        return "\n".join(lines)
    if action == "clipboard" and res.get("op") == "get":
        return f"【剪贴板】{res.get('text') or ''}"
    if action == "open":
        return f"✅ 已打开：{res.get('target') or res.get('path') or res.get('url') or ''}"
    if action == "launch":
        return f"✅ 已启动：{res.get('name') or res.get('app') or ''}"
    if action == "power":
        return f"✅ 已执行电源操作：{res.get('op')}"
    if action == "kill_process":
        return f"✅ 已结束进程 PID {res.get('pid')}"
    if action == "run_command":
        return f"✅ 命令完成（返回码 {res.get('returncode')}）\n{(res.get('stdout') or '').strip()}"
    if action == "service":
        return f"✅ 服务操作 {res.get('op')} {res.get('name') or ''}\n{(res.get('stdout') or '').strip()}"
    return json.dumps(res, ensure_ascii=False, indent=2, default=str)[:4000]