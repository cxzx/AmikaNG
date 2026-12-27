#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 24 小时值守守护进程（Windows 本机，标准库）

作用：把 `orchestrator.py loop` 拉起来并盯住——进程退出/崩溃就重启，
日志按大小切分；同一时间只允许一个实例（logs/forever.pid + tasklist 校验）。

启动（隐藏窗口，不弹授权卡）：
  Start-Process pythonw.exe -ArgumentList "forever.py" -WorkingDirectory <team> -WindowStyle Hidden

停止：taskkill /PID <pid> /T /F（pid 见 logs/forever.pid）
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
PID_FILE = LOGS / "forever.pid"
LOG = LOGS / "forever.log"
MAX_LOG_BYTES = 20 * 1024 * 1024
RESTART_DELAY = 20
INTERVAL = int(os.environ.get("AMIKA_LOOP_INTERVAL", "300"))
BATCH = int(os.environ.get("AMIKA_LOOP_BATCH", "1"))
MIN_PENDING = int(os.environ.get("AMIKA_MIN_PENDING", "2"))


def log(msg: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > MAX_LOG_BYTES:
        LOG.replace(LOG.with_name(f"forever-{datetime.now():%Y%m%d-%H%M%S}.log"))
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


def pid_alive(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
        return str(pid) in out
    except Exception:  # noqa: BLE001
        return False


def already_running() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip() or "0")
    except Exception:  # noqa: BLE001
        return False
    return bool(pid) and pid_alive(pid)


def _argv_overrides() -> None:
    """允许 forever.py --interval N --batch N --min-pending N 覆盖常量。"""
    global INTERVAL, BATCH, MIN_PENDING
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a in ("--interval", "--batch", "--min-pending") and i + 1 < len(args):
            try:
                v = int(args[i + 1])
            except ValueError:
                continue
            if a == "--interval":
                INTERVAL = v
            elif a == "--batch":
                BATCH = v
            else:
                MIN_PENDING = v


def main() -> None:
    _argv_overrides()
    LOGS.mkdir(parents=True, exist_ok=True)
    if already_running():
        log("已有守护进程在跑，本次退出")
        return
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    log(f"守护启动 pid={os.getpid()} interval={INTERVAL}s batch={BATCH}")
    cmd = [sys.executable, str(HERE / "orchestrator.py"), "loop",
           "--interval", str(INTERVAL), "--batch", str(BATCH),
           "--min-pending", str(MIN_PENDING)]
    while True:
        try:
            with LOG.open("a", encoding="utf-8") as fh:
                log("拉起 orchestrator loop")
                proc = subprocess.Popen(cmd, cwd=str(HERE), stdout=fh, stderr=fh,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                code = proc.wait()
            log(f"orchestrator 退出 code={code}，{RESTART_DELAY}s 后重启")
        except KeyboardInterrupt:
            log("收到中断，守护退出")
            return
        except Exception as exc:  # noqa: BLE001
            log(f"拉起失败：{exc}，{RESTART_DELAY}s 后重试")
        time.sleep(RESTART_DELAY)


if __name__ == "__main__":
    main()