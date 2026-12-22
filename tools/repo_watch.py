# -*- coding: utf-8 -*-
"""AmikaNG 仓库共管守护（0.41.15）：每 30 分钟一轮，与 soak72 并行。

每轮：repo_admin sync（巡检报告入库推送）→ repo_admin triage（超模回复新 issue）。
产物只写 data/repo_watch/；不改动主核文件数。
"""
import json
import os
import subprocess
import time
from pathlib import Path

RUN = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest")
SRC = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")
PY = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
OUT = RUN / "data" / "repo_watch"
OUT.mkdir(parents=True, exist_ok=True)
DEADLINE = time.time() + float(os.environ.get("WATCH_HOURS", "72")) * 3600
ROUND_S = 1800


def run(args, timeout=600):
    t0 = time.time()
    try:
        p = subprocess.run([PY, str(SRC / "tools" / "repo_admin.py")] + args,
                           cwd=str(SRC), capture_output=True, text=True, timeout=timeout)
        return {"rc": p.returncode, "secs": round(time.time() - t0, 1),
                "out": (p.stdout or "")[-2000:], "err": (p.stderr or "")[-800:]}
    except Exception as exc:
        return {"rc": -2, "secs": round(time.time() - t0, 1), "out": "", "err": repr(exc)}


def main():
    rnd = 0
    while time.time() < DEADLINE:
        rnd += 1
        rec = {"ts": time.time(), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "round": rnd}
        rec["sync"] = run(["sync"])
        rec["triage"] = run(["triage"])
        with (OUT / "heartbeat.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        time.sleep(ROUND_S)
    print("repo_watch done rounds=%d" % rnd)


if __name__ == "__main__":
    main()