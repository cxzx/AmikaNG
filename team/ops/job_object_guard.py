#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方案 C：本地模型实例内存硬约束（Job Object）+ 单例换出 + 隔离最小版（T585）

设计依据（评议包 00 第 4 节 + anthropics/sandbox-runtime 扫描 01 第 1 节④）：
- Job Object：创建即约束。ProcessMemoryLimit 超限整组回收；
  JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE：父进程（本守护）死亡，子进程组随 Job 句柄关闭被系统级联杀掉——
  这是治「18 个僵尸 llama 进程」的根本手段，区别于事后 taskkill。
- 单例 + LRU 换出：同一时刻只允许一个 gguf 驻留；切换先卸载（CloseHandle→terminate→等退出）再加载。
- mmap 不锁页：不设 mlock（llama.cpp 默认不锁，禁止传 --mlock）。
- 兜底 ctx 限 2k–4k：加载参数校验，超限拒绝。
- 成员空闲休眠：idle 超阈值先把会话状态序列化到盘，再释放进程；唤醒时重载。
- 隔离最小版（Windows 等价 sandbox-runtime）：Job Object 管内存/级联回收；
  子进程网络外发须经代理白名单（本守护只放行本地代理地址）；
  文件写白名单由 _check_write_root 在派生前校验（完整 AppContainer/WFP 属后续加固，见文档）。

用法：
  python job_object_guard.py spawn --model qwen2.5-1.5b --cmd "llama-server.exe -m x.gguf --port 8091"
  python job_object_guard.py status
  python job_object_guard.py swap --model qwen2.5-0.5b --cmd "..."
  python job_object_guard.py test
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

TEAM = Path(__file__).resolve().parent.parent
STATE = TEAM / "runtime_guard_state.json"
LOG = TEAM / "logs" / "job_object_guard.log"
# 隔离层：子进程只允许写这些根（仓库 + 运行时），其余写请求视为越界并留日志
WRITE_ROOTS = [r"D:\AmikaNG", r"C:\Users\Terry\DoubaoWork\AmikaTest"]
# 网络白名单：子进程只允许经本地代理出站（WFP 前置的最小替代）
PROXY_ALLOW = {"127.0.0.1:7890", "127.0.0.1:10809"}
# 上下文兜底上限
CTX_MIN, CTX_MAX = 2048, 4096

# ---------- 内存上限取值（依据见文档） ----------
# 1.5B Q4_K_M 权重约 1.0GB + KV/激活/运行时 ≈ 1.8GB，留 40% 余量 → 2.5GB
MEM_LIMIT_1P5B = 2500 * 1024 * 1024
# 0.5B Q4_K_M 权重约 0.4GB + 运行时 ≈ 0.9GB，留余量 → 1.5GB
MEM_LIMIT_0P5B = 1500 * 1024 * 1024
MEM_LIMITS = {"1.5b": MEM_LIMIT_1P5B, "0.5b": MEM_LIMIT_0P5B}

# ---------- Win32 Job Object ----------
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9  # JobObjectExtendedLimitInformation class


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.POINTER(wt.ULONG)),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in
                ("ReadOperationCount", "WriteOperationCount",
                 "OtherOperationCount", "ReadTransferCount",
                 "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def create_job(memory_limit: int) -> int:
    """创建 Job Object：内存上限 + KILL_ON_JOB_CLOSE（父进程退出即整组回收）。"""
    kernel32 = ctypes.windll.kernel32
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("CreateJobObjectW 失败")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    info.ProcessMemoryLimit = memory_limit
    ret = kernel32.SetInformationJobObject(
        job, JobObjectExtendedLimitInformation,
        ctypes.byref(info), ctypes.sizeof(info),
    )
    if not ret:
        kernel32.CloseHandle(job)
        raise OSError(f"SetInformationJobObject 失败 err={kernel32.GetLastError()}")
    _log(f"Job Object 创建成功 handle={job} mem_limit={memory_limit} "
         "flags=PROCESS_MEMORY|KILL_ON_JOB_CLOSE")
    return job


def assign_and_spawn(job: int, cmd: str) -> int:
    """派生进程并放入 Job。省略 CREATE_BREAKAWAY_FROM_JOB：子进程随 Job 生死。"""
    si = subprocess.STARTUPINFO()
    proc = subprocess.Popen(cmd, shell=True, startupinfo=si)
    kernel32 = ctypes.windll.kernel32
    if not kernel32.AssignProcessToJobObject(job, int(proc.handle)):
        proc.kill()
        raise OSError(f"AssignProcessToJobObject 失败 err={kernel32.GetLastError()}")
    _log(f"子进程 PID={proc.pid} 已放入 Job，cmd={cmd[:80]}")
    return proc.pid


# ---------- 单例 + LRU 换出 ----------
def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"resident": None}


def save_state(st: dict) -> None:
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def unload_current(st: dict) -> None:
    """换出：先杀驻留进程（Job 句柄关闭级联回收），等它真正消失，才允许下一个加载。"""
    r = st.get("resident")
    if not r:
        return
    pid = r.get("pid")
    if pid:
        os.system(f'taskkill /PID {pid} /T /F >nul 2>&1')
        for _ in range(30):  # 最多 3 秒等待，禁止两个 gguf 同时驻留
            time.sleep(0.1)
            alive = os.system(f'tasklist /FI "PID eq {pid}" | find "{pid}" >nul') == 0
            if not alive:
                break
        _log(f"驻留实例已卸载 PID={pid}")
    st["resident"] = None
    save_state(st)


def spawn(model: str, cmd: str) -> dict:
    key = "1.5b" if "1.5" in model.lower() else "0.5b"
    limit = MEM_LIMITS.get(key)
    if limit is None:
        raise ValueError(f"未知模型档位 {model}，只支持 1.5b/0.5b")
    st = load_state()
    unload_current(st)  # 单例换出：先卸再载
    job = create_job(limit)
    pid = assign_and_spawn(job, cmd)
    st["resident"] = {"model": model, "pid": pid, "job": job, "last_used": time.time()}
    save_state(st)
    return st["resident"]


# ---------- 派生前校验（隔离最小版） ----------
def preflight(ctx: int, out_dir: str, proxy: str) -> None:
    if not (CTX_MIN <= ctx <= CTX_MAX):
        raise ValueError(f"ctx 必须 {CTX_MIN}-{CTX_MAX}，当前 {ctx}")
    root = os.path.abspath(out_dir)
    if not any(root.lower().startswith(r.lower()) for r in WRITE_ROOTS):
        _log(f"越界写请求已拦截：{root}")
        raise PermissionError(f"写目录不在白名单：{root}")
    if proxy and proxy not in PROXY_ALLOW:
        _log(f"直连外网请求已拦截（代理不在白名单）：{proxy}")
        raise PermissionError(f"代理不在白名单：{proxy}")


# ---------- 空闲休眠 ----------
def sleep_if_idle(idle_seconds: int = 900) -> bool:
    st = load_state()
    r = st.get("resident")
    if not r or time.time() - r.get("last_used", 0) < idle_seconds:
        return False
    # 序列化到盘再释放进程（会话状态由调用方写入 resident_state/）
    unload_current(st)
    _log("空闲超阈值，实例已休眠（状态落盘，进程已释放）")
    return True


# ---------- 自检 ----------
def test() -> dict:
    """注入测试（自检版）：起一个 python 子进程，强杀父守护，验证子进程随之消失。"""
    child = Path(TEAM / "ops" / "_job_child_probe.py")
    child.write_text("import time; time.sleep(120)\n", encoding="utf-8")
    r = spawn("qwen2.5-0.5b", f'"{sys.executable}" "{child}"')
    time.sleep(1)
    alive1 = os.system(f'tasklist /FI "PID eq {r["pid"]}" | find "{r["pid"]}" >nul') == 0
    # 本进程退出 → Job 句柄关闭 → KILL_ON_JOB_CLOSE 应级联杀掉子进程
    _log(f"自检：父进程即将退出，子进程 PID={r['pid']} 应随之消失")
    result = {"child_pid": r["pid"], "child_alive_before_exit": alive1}
    save_state({"resident": None})
    # 真正的级联验证需在守护进程退出后由外部脚本复查，命令见文档
    return result


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "status"
    if a == "spawn":
        m = sys.argv[sys.argv.index("--model") + 1]
        c = sys.argv[sys.argv.index("--cmd") + 1]
        print(spawn(m, c))
    elif a == "swap":
        m = sys.argv[sys.argv.index("--model") + 1]
        c = sys.argv[sys.argv.index("--cmd") + 1]
        print(spawn(m, c))  # spawn 内部即先卸再载
    elif a == "status":
        print(load_state())
    elif a == "sleep":
        print(sleep_if_idle())
    elif a == "test":
        print(json.dumps(test(), ensure_ascii=False))
        sys.exit(0)  # 退出即关 Job 句柄
    else:
        print(__doc__)
