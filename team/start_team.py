"""团队值守启动器：固环境 + 单实例 + 输出落日志。

老板不在电脑前也要能跑：本文件被 HKCU\\...\\Run 调用（不加计划任务、不写启动文件夹，
那两种会弹系统授权卡）。运行方式：pythonw start_team.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE / "logs"
LOGS.mkdir(parents=True, exist_ok=True)
PID_FILE = LOGS / "forever.pid"
LOG = LOGS / "launcher.log"

os.environ.setdefault("TEAM_ALLOW_GUI_INPUT", "1")   # 允许成员截图之外的键鼠操作（老板已授权）
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("PYTHONUTF8", "1")


def _log(msg: str) -> None:
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")


def _running(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=20).stdout
        return str(pid) in (out or "")
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    if PID_FILE.is_file():
        try:
            old = int(PID_FILE.read_text(encoding="utf-8").strip() or 0)
        except Exception:  # noqa: BLE001
            old = 0
        if old and _running(old):
            _log(f"已有值守在跑 pid={old}，跳过启动")
            return
    pythonw = Path(sys.executable)
    cmd = [str(pythonw), "forever.py", "--interval", "240", "--batch", "2", "--min-pending", "2"]
    # 注意：pid 文件由 forever.py 自己写，这里**不要**预写，否则它会把自己当成"已有实例"直接退出
    proc = subprocess.Popen(cmd, cwd=str(HERE), env=os.environ.copy(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _log(f"值守已拉起 pid={proc.pid}（pid 文件由 forever.py 自己写）")


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:  # pythonw 下 stdout 是 None
        _f = LOG.open("a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or _f
        sys.stderr = sys.stderr or _f
    main()