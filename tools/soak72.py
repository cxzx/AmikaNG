# -*- coding: utf-8 -*-
"""AmikaNG 72 小时耐压测试 + 自研超模持续训练守护（0.41.15）。

每轮（默认 20 分钟）：
  1) 超模自检 selfmodel status --json（"它"自己的状态报告）
  2) supertrain 闭环：教师示范蒸馏 → 续训 → 验证损失验收 → 部署报告
  3) 耐力冒烟：raw chat / 长期记忆写入读取 / 桌宠进程存活
  4) 心跳 JSONL + 每 6 小时阶段摘要；连续 3 轮训练崩溃则停机告警
所有产物只写 data/soak72/ 与日志，不改动主核文件数。
"""
import json
import os
import subprocess
import sys
import time
import ctypes
from pathlib import Path

ROOT = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest")
PY = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
OUT = ROOT / "data" / "soak72"
OUT.mkdir(parents=True, exist_ok=True)
HEART = OUT / "heartbeat.jsonl"
SUMMARY = OUT / "summary.json"
ALERT = OUT / "ALERT.txt"
HOURS = float(os.environ.get("SOAK_HOURS", "72"))
ROUND_S = float(os.environ.get("SOAK_ROUND_S", "1200"))
PET_PID = int(os.environ.get("SOAK_PET_PID", "0"))
_pidfile = OUT / "pet_pid.txt"
if _pidfile.is_file():
    try:
        PET_PID = int(_pidfile.read_text().strip())
    except Exception:
        pass
DEADLINE = time.time() + HOURS * 3600


def run(args, timeout=900):
    t0 = time.time()
    try:
        p = subprocess.run([PY, "-m", "amika_ng"] + args, cwd=str(ROOT),
                           capture_output=True, text=True, timeout=timeout)
        return {"rc": p.returncode, "secs": round(time.time() - t0, 1),
                "out": (p.stdout or "")[-4000:], "err": (p.stderr or "")[-2000:]}
    except subprocess.TimeoutExpired:
        return {"rc": -1, "secs": timeout, "out": "", "err": "timeout"}
    except Exception as exc:
        return {"rc": -2, "secs": round(time.time() - t0, 1), "out": "", "err": repr(exc)}


def pet_alive(pid):
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def jload(s):
    try:
        return json.loads(s)
    except Exception:
        return {}


def main():
    rnd = 0
    crash_streak = 0
    phase_start = time.time()
    phase_rounds = 0
    phase_val = []
    while time.time() < DEADLINE:
        rnd += 1
        phase_rounds += 1
        rec = {"ts": time.time(), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "round": rnd}
        st = run(["selfmodel", "status", "--json"], timeout=120)
        sj = jload(st["out"])
        bk = sj.get("backend") or {}
        rec["self_status"] = {"rc": st["rc"], "val_loss": bk.get("val_loss"),
                              "steps": bk.get("steps"), "params": bk.get("params"),
                              "errors": (bk.get("stats") or {}).get("errors")}
        tr = run(["selfmodel", "supertrain", "--json"], timeout=1800)
        rec["supertrain"] = {"rc": tr["rc"], "secs": tr["secs"], "err": tr["err"][-500:]}
        tj = jload(tr["out"])
        val = ((tj.get("best") or {}).get("val_loss")) or tj.get("new_val") or tj.get("val_loss")
        if val is not None:
            phase_val.append(float(val))
            rec["supertrain"]["val"] = float(val)
        if tr["rc"] != 0:
            crash_streak += 1
        else:
            crash_streak = 0
        ch = run(["selfmodel", "chat", "--raw", "--greedy", "--max-tokens", "24", "你好，报一下你的状态"], timeout=180)
        rec["chat"] = {"rc": ch["rc"], "reply": (ch["out"] or "").strip()[-200:]}
        mm = run(["memory", "add", "soak72 心跳 round=%d" % rnd], timeout=120)
        mq = run(["memory", "search", "soak72 心跳"], timeout=120)
        rec["memory"] = {"add_rc": mm["rc"], "search_rc": mq["rc"]}
        rec["pet_alive"] = pet_alive(PET_PID)
        rec["crash_streak"] = crash_streak
        with HEART.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if crash_streak >= 3:
            ALERT.write_text("round=%d 连续3轮 supertrain 失败，停机待人工检查\n%s" % (rnd, tr["err"]), encoding="utf-8")
            break
        if time.time() - phase_start >= 6 * 3600:
            summ = {"phase_end": time.strftime("%Y-%m-%d %H:%M:%S"), "rounds": phase_rounds,
                    "val_first": phase_val[0] if phase_val else None,
                    "val_last": phase_val[-1] if phase_val else None,
                    "val_min": min(phase_val) if phase_val else None,
                    "hours_left": round((DEADLINE - time.time()) / 3600, 2)}
            SUMMARY.write_text(json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
            phase_start = time.time()
            phase_rounds = 0
            phase_val = []
        time.sleep(ROUND_S)
    summ = {"finished": time.strftime("%Y-%m-%d %H:%M:%S"), "rounds": rnd,
            "hours_left": round(max(0.0, (DEADLINE - time.time())) / 3600, 2),
            "alert": ALERT.exists()}
    SUMMARY.write_text(json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
    print("soak72 done rounds=%d" % rnd)


if __name__ == "__main__":
    main()