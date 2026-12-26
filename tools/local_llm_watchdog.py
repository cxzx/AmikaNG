# -*- coding: utf-8 -*-
"""本地托底服务的看守（watchdog）。

为什么需要它：`serve_local_llm.py` 是"云端全挂时唯一的嘴"，它自己挂掉以后
没有任何东西会把它拉起来。这个看守每 15 秒确认一次本地端口能出词，不能就重拉。

v2 针对"意外时兜不住"做了七件事（2026-12-26）：
  1. **分档模型**：内存够用 1.5B，不够自动降到 0.5B，再不够就明说"内存不足"，
     不硬撑——之前 1.1GB 可用内存下反复加载 1GB 模型，直接雪崩成 12 个僵死进程。
  2. **内存前置闸门**：可用内存 < 该档需求就不 spawn，写 `deferred` 原因，下轮再试。
  3. **不重复拉起**：端口已在 LISTEN 或上次拉起在 GRACE 秒内且进程还活着，就只等不杀，
     避免"加载中→被判死→再拉一个"的实例爆炸。
  4. **清场严格匹配**：同时匹配 python.exe 与 pythonw.exe（旧版只匹配前者，
     漏杀 pythonw 起的真服务，导致误判"已自愈"）。
  5. **端口可换**：默认 8090（8081 曾被一个不可杀的僵死进程占住），
     可用 --port 或 AMIKA_LOCAL_PORT 覆盖。
  6. **卡死识别**：/health 能答但 inflight_s 超 STUCK_INFLIGHT_S 判卡死。
  7. **看守自己不死**：每轮包 try/except 写 watchdog.log。

用法：
    python watchdog.py                 # 长驻看守（开机自启跑这个）
    python watchdog.py --once          # 单次巡检，返回码 0=健康 1=不健康
    python watchdog.py --once --json   # 机读
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON = sys.executable
PID_FILE = HERE / "watchdog.pid"
STATUS_FILE = HERE / "watchdog_status.json"
SERVICE_LOG = HERE / "cpu.out.log"
SERVICE_ERR = HERE / "cpu.err.log"

# 分档：内存越大用越大的模型；need_mb 是"进程 + 模型 + 余量"的经验值
TIERS = [
    {
        "tier": "1.5b",
        "paths": [
            r"D:\AmikaNG\models\qwen2.5-1.5b-instruct-q4_k_m.gguf",
            r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG\models\qwen2.5-1.5b-instruct-q4_k_m.gguf",
        ],
        "need_mb": 1700,
        "alias": "qwen2.5-1.5b-instruct",
    },
    {
        "tier": "0.5b",
        "paths": [
            r"D:\AmikaNG\models\qwen2.5-0.5b-instruct-q4_k_m.gguf",
            r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG\models\qwen2.5-0.5b-instruct-q4_k_m.gguf",
        ],
        "need_mb": 900,
        "alias": "qwen2.5-1.5b-instruct",  # 对外仍用这个名字，网关 model_map 不用改
    },
]

DEFAULT_PORT = 8090
CHECK_INTERVAL = 15
GRACE_S = 150          # 刚拉起后这段时间内只等不杀
COLD_LOAD_WAIT = 240   # 内存吃紧时加载会被页文件拖慢，90s 不够，给到 4 分钟
STUCK_INFLIGHT_S = 150


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def free_mb() -> int:
    """当前可用物理内存（MB）。"""
    class _MEM(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    try:
        m = _MEM()
        m.dwLength = ctypes.sizeof(_MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
        return int(m.ullAvailPhys // (1024 * 1024))
    except Exception:  # noqa: BLE001 - 拿不到就当内存充足，不因为探测失败不兜底
        return 99999


def _load_status() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"restarts": 0, "last_error": "", "started_watchdog_at": _now()}


def _save_status(data: dict) -> None:
    try:
        STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def port_listening(port: int) -> bool:
    """端口是否已被监听（用 Get-NetTCPConnection，避免 netstat 解析各家格式）。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | "
             "Measure-Object).Count"],
            capture_output=True, text=True, timeout=20,
        )
        return (out.stdout or "").strip().strip('"') not in ("", "0")
    except (OSError, subprocess.SubprocessError):
        return False


def serve_pids() -> list[int]:
    """所有跑着 serve_local_llm.py 的 python/pythonw 进程。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | "
             "Where-Object { $_.CommandLine -match 'serve_local_llm' } | "
             "Select-Object -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=30,
        )
        return [int(x) for x in (out.stdout or "").split() if x.strip().isdigit()]
    except (OSError, subprocess.SubprocessError):
        return []


def health(port: int, timeout: float = 6.0) -> dict:
    """探测 /health；把"活着但生成卡死"也判为不健康。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        inflight = float(data.get("inflight_s") or 0)
        info = {"ok": bool(data.get("ok")), "loaded": bool(data.get("loaded")), "raw": data}
        if inflight > STUCK_INFLIGHT_S:
            info.update({"ok": False, "error": f"生成卡死 {inflight:.0f}s 未返回"})
        return info
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"ok": False, "loaded": False, "error": f"{type(exc).__name__}: {exc}"}


def pick_tier(avail_mb: int) -> tuple[dict | None, str]:
    """按可用内存挑档；返回 (档位, 说明)。"""
    for tier in TIERS:
        path = next((p for p in tier["paths"] if Path(p).exists()), None)
        if not path:
            continue
        if avail_mb >= tier["need_mb"]:
            return dict(tier, path=path), f"{tier['tier']}（可用 {avail_mb}MB ≥ 需 {tier['need_mb']}MB）"
        skipped = f"{tier['tier']} 需 {tier['need_mb']}MB 可用仅 {avail_mb}MB"
        if tier is TIERS[-1]:
            return None, skipped
    return None, "找不到本地模型文件（D 盘与仓库副本都没有）"


def kill_stale() -> list[int]:
    killed: list[int] = []
    for pid in serve_pids():
        if pid == os.getpid():
            continue
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=20)
            killed.append(pid)
        except (OSError, subprocess.SubprocessError):
            pass
    return killed


def start_service(tier: dict, port: int) -> dict:
    args = [
        PYTHON, str(HERE / "serve_local_llm.py"),
        "--model", tier["path"], "--port", str(port),
        "--n-gpu-layers", "0",                       # 3GB 卡上 GPU 解码崩 0xe06d7363，固定 CPU
        "--alias", tier["alias"],
        "--min-free-mb", str(max(200, tier["need_mb"] - 400)),  # 服务端自己再兜一道
    ]
    try:
        with open(SERVICE_LOG, "a", encoding="utf-8") as out, open(SERVICE_ERR, "a", encoding="utf-8") as err:
            proc = subprocess.Popen(
                args, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                close_fds=True,
            )
        return {"ok": True, "pid": proc.pid, "tier": tier["tier"], "model": tier["path"]}
    except OSError as exc:
        return {"ok": False, "error": f"拉起失败: {exc}"}


def ensure_service(status: dict, port: int) -> dict:
    status["last_check_at"] = _now()
    status["port"] = port
    h = health(port)
    avail = free_mb()
    status["free_mb"] = avail

    if h.get("ok") and h.get("loaded"):
        status.update({"healthy": True, "last_healthy_at": status["last_check_at"],
                       "last_error": "", "deferred": ""})
        tier_name = (h.get("raw") or {}).get("tier") or (h.get("raw") or {}).get("model_tier")
        if tier_name:
            status["tier"] = tier_name
        return status

    status["healthy"] = False
    reason = h.get("error") or "服务在但未加载模型"

    # 刚拉起还在加载：只等，不杀不拉（这是旧版实例爆炸的主因）
    last_spawn = status.get("last_spawn_at") or ""
    if last_spawn:
        try:
            age = (datetime.now() - datetime.fromisoformat(last_spawn)).total_seconds()
        except ValueError:
            age = 1e9
        alive = bool(serve_pids())
        if age < GRACE_S and (alive or port_listening(port)):
            status["last_error"] = f"{reason}｜{int(age)}s 前刚拉起，仍在加载，继续等（不重启）"
            return status

    tier, why = pick_tier(avail)
    if tier is None:
        # 内存/文件不满足：明确记录，不去抢内存（抢了会更糟）
        status["deferred"] = why
        status["last_error"] = f"{reason}｜本轮不拉起：{why}"
        return status

    # 连续失败退避：机器进入死锁状态时（进程拉起来但永远加载不完），
    # 每 2 分钟再拉一个只会把内存彻底吃光。连续 3 次失败就退避 10 分钟再试。
    fails = int(status.get("consecutive_failures") or 0)
    retry_after = status.get("retry_after") or ""
    if retry_after:
        try:
            if datetime.now() < datetime.fromisoformat(retry_after):
                status["last_error"] = (f"{reason}｜连续失败 {fails} 次，退避到 {retry_after} 再试"
                                        "（避免把内存拖死）")
                return status
        except ValueError:
            pass

    killed = kill_stale()
    time.sleep(1)
    started = start_service(tier, port)
    status["restarts"] = int(status.get("restarts") or 0) + 1
    status["last_restart_at"] = status["last_spawn_at"] = _now()
    status["tier"] = tier["tier"]
    status["deferred"] = ""
    status["last_error"] = f"{reason}｜已清理残留 {killed or '无'}｜按 {why} 拉起"
    if not started.get("ok"):
        status["last_error"] += f"｜{started.get('error')}"
        return status

    deadline = time.monotonic() + COLD_LOAD_WAIT
    while time.monotonic() < deadline:
        time.sleep(3)
        h = health(port)
        if h.get("ok") and h.get("loaded"):
            status.update({"healthy": True, "last_healthy_at": _now(),
                           "consecutive_failures": 0, "retry_after": "",
                           "last_error": f"{reason}｜已重拉恢复（{tier['tier']}）"})
            return status
    fails += 1
    status["consecutive_failures"] = fails
    if fails >= 3:
        status["retry_after"] = (datetime.now() + timedelta(minutes=10)).isoformat(timespec="seconds")
    status["last_error"] += (f"｜重拉后 {COLD_LOAD_WAIT}s 内仍未就绪（连续失败 {fails} 次"
                             + (f"，退避到 {status['retry_after']}" if fails >= 3 else "") + "）")
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="本地托底服务看守")
    ap.add_argument("--once", action="store_true", help="只检查一次")
    ap.add_argument("--json", action="store_true", help="机读输出")
    ap.add_argument("--interval", type=int, default=CHECK_INTERVAL)
    ap.add_argument("--port", type=int, default=int(os.environ.get("AMIKA_LOCAL_PORT") or DEFAULT_PORT))
    args = ap.parse_args(argv)

    status = _load_status()
    if args.once:
        status = ensure_service(status, args.port)
        _save_status(status)
        if args.json:
            print(json.dumps(status, ensure_ascii=False))
        else:
            print(("健康" if status.get("healthy") else "不健康")
                  + f"｜档位 {status.get('tier') or '-'}｜可用内存 {status.get('free_mb')}MB"
                  + f"｜累计重拉 {status.get('restarts', 0)} 次"
                  + (f"｜{status.get('last_error')}" if status.get("last_error") else ""))
        return 0 if status.get("healthy") else 1

    if PID_FILE.exists():
        try:
            old = int(PID_FILE.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            old = 0
        if old and old != os.getpid():
            try:
                os.kill(old, 0)
                print(f"已有一个看护在跑（pid={old}），退出", flush=True)
                return 0
            except OSError:
                pass
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    status["started_watchdog_at"] = _now()
    print(f"[{_now()}] 看护启动 pid={os.getpid()}，端口 {args.port}，每 {args.interval}s 检查", flush=True)
    try:
        while True:
            try:
                status = ensure_service(status, args.port)
            except Exception as exc:  # noqa: BLE001 - 看守自己绝不能死
                status["last_error"] = f"看守循环异常: {type(exc).__name__}: {exc}"
                status["healthy"] = False
                import traceback
                try:
                    with open(HERE / "watchdog.log", "a", encoding="utf-8") as fh:
                        fh.write(f"[{_now()}] {traceback.format_exc()}\n")
                except OSError:
                    pass
            _save_status(status)
            print(f"[{_now()}] healthy={status.get('healthy')} tier={status.get('tier')} "
                  f"mem={status.get('free_mb')}MB {status.get('last_error') or ''}", flush=True)
            time.sleep(max(5, args.interval))
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            PID_FILE.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())