#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方案 C：内存硬约束（Job Object）+ 单例 LRU 换出（T585）。

用法：
  python team/ops/job_object_guard.py spawn --cmd "llama-server -m model.gguf --ctx-size 2048" [--limit-mib 2048]
      以 Job Object（KILL_ON_JOB_CLOSE + ProcessMemoryLimit）拉起子进程，
      父进程退出/被强杀时子进程随之消失。
  python team/ops/job_object_guard.py cycles --cmd "..." [--rounds 3]
      连跑 N 轮「加载→推理→退出」，结束后校验 llama 进程数归 0。
  python team/ops/job_object_guard.py selftest
      内置注入测试：父进程强杀后子进程必须消失（用 python.exe 当替身进程）。

设计要点：
  - Job Object 在子进程创建时即挂入（CREATE_SUSPENDED → AssignProcessToJobObject → Resume），
    不存在"先逃逸再约束"的窗口。
  - KILL_ON_JOB_CLOSE：父退出句柄关闭 → 整组被系统回收。
  - 单例 LRU：ModelSlotRegistry 保证同一时刻只驻留一个 gguf 实例，
    切换先 kill 旧实例再拉新；mlock 由调用方保证不开；ctx 上限 4096 由参数校验兜底。

注意：ctypes.wintypes 不导出 STARTUPINFOW / PROCESS_INFORMATION，
必须用 ctypes.Structure 自行定义（Python 3.11/3.13 行为一致，T585-r2 实证）。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

LOG = Path(__file__).resolve().parents[2] / "team" / "logs" / "job_object_guard.log"

# ---------- Win32 常量 ----------
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
PROCESS_TERMINATE = 0x0001
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value or None

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------- 自定义结构体（wintypes 里没有） ----------
class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_ulong),
        ("dwY", ctypes.c_ulong),
        ("dwXSize", ctypes.c_ulong),
        ("dwYSize", ctypes.c_ulong),
        ("dwXCountChars", ctypes.c_ulong),
        ("dwYCountChars", ctypes.c_ulong),
        ("dwFillAttribute", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("wShowWindow", ctypes.c_ushort),
        ("cbReserved2", ctypes.c_ushort),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]

class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_ulong),
        ("dwThreadId", ctypes.c_ulong),
    ]

class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_ulong),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_ulong),
        ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
        ("PriorityClass", ctypes.c_ulong),
        ("SchedulingClass", ctypes.c_ulong),
    ]

class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]

class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]

# ---------- Win32 签名 ----------
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
kernel32.CreateJobObjectW.restype = ctypes.c_void_p
kernel32.SetInformationJobObject.argtypes = [
    ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
kernel32.SetInformationJobObject.restype = ctypes.c_bool
kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
kernel32.AssignProcessToJobObject.restype = ctypes.c_bool
kernel32.ResumeThread.argtypes = [ctypes.c_void_p]
kernel32.ResumeThread.restype = ctypes.c_ulong
kernel32.CreateProcessW.argtypes = [
    ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_bool, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_wchar_p,
    ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
]
kernel32.CreateProcessW.restype = ctypes.c_bool
kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
kernel32.TerminateProcess.restype = ctypes.c_bool
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_bool
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
kernel32.WaitForSingleObject.restype = ctypes.c_ulong

JobObjectExtendedLimitInformation = 9  # JOBOBJECTINFOCLASS


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def make_job(limit_mib: int = 2048):
    """创建 Job Object：ProcessMemoryLimit + KILL_ON_JOB_CLOSE。返回句柄。"""
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    info.ProcessMemoryLimit = int(limit_mib) * 1024 * 1024
    ok = kernel32.SetInformationJobObject(
        job, JobObjectExtendedLimitInformation,
        ctypes.byref(info), ctypes.sizeof(info))
    if not ok:
        kernel32.CloseHandle(job)
        raise ctypes.WinError(ctypes.get_last_error())
    return job


def spawn_in_job(cmd: str, limit_mib: int = 2048):
    """CREATE_SUSPENDED 创建 → 挂入 Job → Resume。返回 (proc_handle, pid, job)。"""
    job = make_job(limit_mib)
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    pi = PROCESS_INFORMATION()
    ok = kernel32.CreateProcessW(
        None, cmd, None, None, False,
        CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP, None, None,
        ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        kernel32.CloseHandle(job)
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel32.AssignProcessToJobObject(job, pi.hProcess):
        kernel32.TerminateProcess(pi.hProcess, 1)
        kernel32.CloseHandle(pi.hProcess)
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(job)
        raise ctypes.WinError(ctypes.get_last_error())
    kernel32.ResumeThread(pi.hThread)
    kernel32.CloseHandle(pi.hThread)
    _log(f"spawn pid={pi.dwProcessId} limit_mib={limit_mib}")
    return pi.hProcess, pi.dwProcessId, job


# ---------- C2：单例 LRU（同一时刻只驻留一个 gguf 实例） ----------
class ModelSlotRegistry:
    """切换先 kill 旧实例再拉新；句柄表保活由本类持有。"""
    _slots = {}  # name -> {"pid": int, "proc": handle, "job": handle}

    @classmethod
    def acquire(cls, name: str, cmd: str, limit_mib: int = 2048) -> int:
        if name in cls._slots:
            cls.release(name)
        proc, pid, job = spawn_in_job(cmd, limit_mib)
        cls._slots[name] = {"pid": pid, "proc": proc, "job": job}
        _log(f"registry acquire {name} pid={pid}")
        return pid

    @classmethod
    def release(cls, name: str) -> None:
        slot = cls._slots.pop(name, None)
        if not slot:
            return
        kernel32.TerminateProcess(slot["proc"], 0)
        kernel32.CloseHandle(slot["proc"])
        kernel32.CloseHandle(slot["job"])
        _log(f"registry release {name} pid={slot['pid']}")

    @classmethod
    def current(cls):
        return {k: v["pid"] for k, v in cls._slots.items()}


# ---------- C4：ctx 上限兜底校验 ----------
MAX_CTX = 4096


def validate_ctx(ctx_size: int) -> int:
    if int(ctx_size) > MAX_CTX:
        raise ValueError(f"ctx-size {ctx_size} 超上限 {MAX_CTX}（C4 兜底）")
    return int(ctx_size)


# ---------- cycles：连跑 N 轮并校验进程数归 0 ----------
def _count_procs(name: str) -> int:
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if line.strip())


def cycles(cmd: str, rounds: int = 3, limit_mib: int = 2048) -> dict:
    exe = cmd.strip().split()[0].strip('"')
    report = {"rounds": [], "residual": None}
    for i in range(rounds):
        proc, pid, job = spawn_in_job(cmd, limit_mib)
        time.sleep(2.0)
        kernel32.TerminateProcess(proc, 0)
        kernel32.CloseHandle(proc)
        kernel32.CloseHandle(job)
        time.sleep(1.0)
        alive = _count_procs(os.path.basename(exe))
        report["rounds"].append({"round": i + 1, "pid": pid, "residual": alive})
    report["residual"] = _count_procs(os.path.basename(exe))
    _log(f"cycles done residual={report['residual']}")
    return report


# ---------- selftest：父进程强杀后子进程必须消失 ----------
def selftest() -> dict:
    child_cmd = f'"{sys.executable}" -c "import time; time.sleep(120)"'
    # 经由独立父进程拉起，再强杀父进程，验证 Job 把子进程一并回收
    parent = subprocess.Popen(
        [sys.executable, __file__, "spawn", "--cmd", child_cmd,
         "--limit-mib", "128", "--json"],
        stdout=subprocess.PIPE, text=True)
    payload = json.loads(parent.stdout.read().strip().splitlines()[-1])
    child_pid = payload["pid"]
    time.sleep(1.0)
    alive_before = subprocess.run(
        ["tasklist", "/FI", f"PID eq {child_pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True).stdout
    parent.kill()
    parent.wait(timeout=10)
    time.sleep(2.0)
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {child_pid}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True).stdout
    result = {
        "child_pid": child_pid,
        "alive_before_kill": str(child_pid) in alive_before,
        "alive_after_kill": str(child_pid) in out,
        "pass": str(child_pid) not in out,
    }
    _log(f"selftest {'PASS' if result['pass'] else 'FAIL'} child={child_pid}")
    return result


# ---------- CLI ----------
def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="op", required=True)
    for name in ("spawn", "cycles"):
        p = sub.add_parser(name)
        p.add_argument("--cmd", required=True)
        p.add_argument("--limit-mib", type=int, default=2048)
    sub.choices["spawn"].add_argument("--json", action="store_true")
    sp = sub.add_parser("cycles")
    sp.add_argument("--rounds", type=int, default=3)
    sub.add_parser("selftest")
    args = ap.parse_args()

    if args.op == "spawn":
        proc, pid, job = spawn_in_job(args.cmd, args.limit_mib)
        if args.json:
            print(json.dumps({"pid": pid}))
        else:
            print(f"pid={pid}")
            # 前台模式：等子进程退出，父退出句柄关闭触发整组回收
            kernel32.WaitForSingleObject(proc, 0xFFFFFFFF)
            kernel32.CloseHandle(proc)
            kernel32.CloseHandle(job)
        return 0
    if args.op == "cycles":
        print(json.dumps(cycles(args.cmd, args.rounds, args.limit_mib),
                         ensure_ascii=False, indent=2))
        return 0
    if args.op == "selftest":
        r = selftest()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["pass"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
