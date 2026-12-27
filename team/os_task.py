#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单任务执行器：给一个任务号，独立进程跑完它。

独立进程的好处：orchestrator 的全局状态（预算/用量/配置）在每个任务里都是干净的，
一条任务崩了不会拖死别的任务。调度交给 os_sprint.py（它负责认领与并发数）。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
sys.path.insert(0, str(TEAM))

# pythonw 下 stdout 可能是 None，先兜住，否则任何 print 都会炸
if sys.stdout is None or sys.stderr is None:
    _fh = open(TEAM / "logs" / "os_task.stdout.log", "a", encoding="utf-8")
    sys.stdout = sys.stdout or _fh
    sys.stderr = sys.stderr or _fh

import orchestrator as O  # noqa: E402

LOGS = TEAM / "logs"
LOGS.mkdir(parents=True, exist_ok=True)
LOCK = LOGS / "board.lock"


def acquire(timeout: float = 180.0) -> None:
    t0 = time.time()
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return
        except FileExistsError:
            if time.time() - t0 > timeout:
                try:
                    LOCK.unlink()
                except OSError:
                    pass
            time.sleep(0.03)


def release() -> None:
    try:
        LOCK.unlink()
    except OSError:
        pass


def _write(b: dict) -> None:
    # Windows 上 os.replace 撞到别的进程持有目标文件会抛 WinError 5（拒绝访问），
    # 这里用唯一临时名 + 退避重试，避免把整条任务炸成 blocked（实测 T202）。
    data = json.dumps(b, ensure_ascii=False, indent=2)
    last = None
    for i in range(15):
        tmp = O.BOARD.with_name(f"{O.BOARD.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, O.BOARD)
            return
        except (PermissionError, OSError) as exc:
            last = exc
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            time.sleep(0.15 * (i + 1))
    raise RuntimeError(f"写看板失败（多次重试）：{last}")


def _read() -> dict:
    # 并发时别的进程正在 os.replace，直接读会 PermissionError，重试几次
    last = None
    for i in range(12):
        try:
            return json.loads(O.BOARD.read_text(encoding="utf-8"))
        except (PermissionError, OSError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(0.12 * (i + 1))
    raise RuntimeError(f"读看板失败：{last}")


CURRENT = {"tid": None}


def _merge_write(snapshot: dict) -> None:
    """只把本进程负责的那条任务合并进磁盘最新板。

    run_task 内部持有的是任务开始时读的**旧快照**，如果直接整份写回，
    会把并发兄弟进程刚写入的结果覆盖掉（实测 T203 的产出被压成 189 字）。
    """
    acquire()
    try:
        disk = _read()
        tid = CURRENT["tid"]
        old = {x["id"]: x for x in snapshot.get("tasks", [])}
        merged = []
        for x in disk["tasks"]:
            merged.append(old.get(x["id"], x) if x["id"] == tid else x)
        have = {x["id"] for x in disk["tasks"]}
        for x in snapshot.get("tasks", []):
            if x["id"] not in have:
                merged.append(x)
        disk["tasks"] = merged
        disk["next_id"] = max(disk.get("next_id", 1), snapshot.get("next_id", 1))
        _write(disk)
    finally:
        release()


O.save_board = _merge_write


def set_status(tid: str, status: str, result: str = "") -> None:
    acquire()
    try:
        b = _read()
        for x in b["tasks"]:
            if x["id"] == tid:
                x["status"] = status
                if result:
                    x["result"] = result[:4000]
                x["finished"] = O.now()
        _write(b)
    finally:
        release()


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: os_task.py <任务号>")
        return 2
    tid = sys.argv[1]
    CURRENT["tid"] = tid
    b = _read()
    t = next((x for x in b["tasks"] if x["id"] == tid), None)
    if not t:
        print(f"没这个任务：{tid}")
        return 2

    name = O.MEMBERS.get(t["owner"], {}).get("name", t["owner"])
    print(f"▶ {tid} → {name}：{t['title']}", flush=True)
    t0 = time.time()
    try:
        O.run_task(t)
        dt = time.time() - t0
        # 复核：run_task 有时不落 final 状态
        acquire()
        try:
            nb = _read()
            cur = next((x for x in nb["tasks"] if x["id"] == tid), None)
            st = cur.get("status") if cur else "?"
            if cur and st in ("doing", "pending", "done"):
                # 落盘闸门：结果里带机器可读的落盘报告且 files 为空时，不许记 done
                res = cur.get("result") or ""
                zero_files = False
                m = re.search(r'"files"\s*:\s*\[(.*?)\]', res, re.S)
                if m is not None and not m.group(1).strip():
                    zero_files = True
                if zero_files:
                    cur["status"] = "blocked"
                    cur["finished"] = O.now()
                    cur["result"] = (
                        "[零落盘闸门] 本轮没有写出任何文件，已判 blocked 而非 done。原始结果：\n" + res
                    )[:4000]
                    _write(nb)
                    st = "blocked"
                elif st in ("doing", "pending"):
                    cur["status"] = "done"
                    cur["finished"] = O.now()
                    _write(nb)
                    st = "done"
        finally:
            release()
        print(f"✔ {tid} 结束 {dt:.0f}s 状态={st}", flush=True)
        return 0
    except BaseException as e:  # noqa: BLE001  包含 SystemExit
        dt = time.time() - t0
        tb = traceback.format_exc()
        set_status(tid, "blocked", f"单任务执行失败（{dt:.0f}s）{type(e).__name__}: {e}\n{tb[-1500:]}")
        print(f"✖ {tid} 失败 {dt:.0f}s {type(e).__name__}: {e}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())