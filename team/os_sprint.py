#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OS 子项目并发冲刺调度器

设计：本文件只做「认领 + 并发控制」，真正的执行交给独立子进程 os_task.py。
  - 每个任务一个干净进程，orchestrator 的全局状态互不污染，一崩不拖累别的
  - 认领在 logs/board.lock 内完成（O_EXCL），不会两个 worker 抢同一条
  - 旧 loop 只抓 pending，本器认领后置 doing，天然避让，不需要杀任何进程

用法：
  python os_sprint.py --conc 3
  python os_sprint.py --conc 3 --scopes autodrive-os,villa-os
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
LOGS = TEAM / "logs"
LOGS.mkdir(parents=True, exist_ok=True)
BOARD = TEAM / "board.json"
LOCK = LOGS / "board.lock"
LOG = LOGS / f"os_sprint-{datetime.now():%Y%m%d-%H%M%S}.log"

NAME2ID = {
    "墨岩": "moyan", "青岚": "qinglan", "松间": "songjian", "云迟": "yunchi",
    "白露": "bailu", "长庚": "changeng", "砚舟": "yanzhou", "玄圃": "xuanpu",
    "停云": "tingyun", "知微": "zhiwei", "守拙": "shouzhuo", "执衡": "zhiheng",
}


def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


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


def read_board() -> dict:
    return json.loads(BOARD.read_text(encoding="utf-8"))


def write_board(b: dict) -> None:
    tmp = BOARD.with_name(BOARD.name + ".tmp")
    tmp.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, BOARD)


def claim_next(scopes: set[str]) -> dict | None:
    acquire()
    try:
        b = read_board()
        cands = [t for t in b["tasks"]
                 if t.get("status") == "pending" and t.get("scope") in scopes]
        if not cands:
            return None
        cands.sort(key=lambda x: (x.get("priority", 3), x["id"]))
        t = cands[0]
        # 兜底：owner 必须是 id
        o = str(t.get("owner") or "")
        if o in NAME2ID:
            t["owner"] = NAME2ID[o]
        t["status"] = "doing"
        t["claimed_by"] = "os_sprint"
        t["started"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        write_board(b)
        return t
    finally:
        release()


def run_one(t: dict) -> tuple[str, int, float]:
    tid = t["id"]
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(TEAM / "os_task.py"), tid],
        cwd=str(TEAM), capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    dt = time.time() - t0
    tail = (proc.stdout or "").strip().splitlines()[-2:]
    log(f"{tid} 退出码={proc.returncode} 用时={dt:.0f}s | {' / '.join(x[:120] for x in tail)}")
    if proc.returncode != 0 and (proc.stderr or "").strip():
        log(f"{tid} stderr: {(proc.stderr or '').strip()[-300:]}")
    return tid, proc.returncode, dt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--conc", type=int, default=3)
    ap.add_argument("--scopes", default="autodrive-os,villa-os,amika-ng")
    a = ap.parse_args()
    scopes = {s.strip() for s in a.scopes.split(",") if s.strip()}

    b = read_board()
    todo = sorted([t for t in b["tasks"] if t.get("status") == "pending" and t.get("scope") in scopes],
                  key=lambda x: (x.get("priority", 3), x["id"]))
    log(f"启动 conc={a.conc} scopes={sorted(scopes)} 待办={len(todo)} {[t['id'] for t in todo]}")

    ok = bad = 0
    with ThreadPoolExecutor(max_workers=a.conc) as pool:
        futures = set()
        while True:
            while len(futures) < a.conc:
                t = claim_next(scopes)
                if not t:
                    break
                log(f"认领 {t['id']} → {t.get('owner')}：{t['title'][:40]}")
                futures.add(pool.submit(run_one, t))
            if not futures:
                break
            for fut in as_completed(list(futures), timeout=3600):
                futures.discard(fut)
                tid, rc, dt = fut.result()
                if rc == 0:
                    ok += 1
                else:
                    bad += 1
                break

    b = read_board()
    left = [t["id"] for t in b["tasks"] if t.get("status") == "pending" and t.get("scope") in scopes]
    log(f"收尾：成功 {ok} 失败 {bad}；剩余 pending {left or '无'}")


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        import traceback
        log("整体异常：\n" + traceback.format_exc())
        raise