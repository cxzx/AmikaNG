"""把 Colab Pro 通道下放给团队：成员用 `[[colab:...]]` 自己起浏览器、跑 T4 接力、看日志。

底层复用已经跑通过的东西（2026-12-23 03:28 一次完整成功：连 T4 用 9 秒，460 秒跑完，
产物 best.npz/best.pt/train.log/relay_meta.json 落到 Drive）：
  · colab_profile      已登录的 Chrome 用户档案
  · start_colab_chrome.ps1  （CDP 9222）
  · colab_relay_run.py  无头接力（现已支持命令行传 Notebook URL）
  · colab_keepalive.py  保活防 idle

权限：需要 roster.json 里的 `colab` 权限。
子命令：
  colab:status               CDP 是否在跑、最近一次接力的日志尾
  colab:start                起 Chrome（9222，已登录档案）
  colab:stop                 关掉这个档案的 Chrome
  colab:relay [notebook_url] 跑接力（后台，回 pid 与日志路径）
  colab:keepalive [小时]     保活（后台，默认 12 小时）
  colab:log [行数]           最近一次接力日志的尾部
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
RELAY = ROOT / "kaggle_publish" / "colab_out" / "colab_relay_run.py"
KEEPALIVE = ROOT / "colab_keepalive.py"
OUT_DIR = ROOT / "kaggle_publish" / "colab_out"
START_PS1 = ROOT / "start_colab_chrome.ps1"
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
LOG_DIR = HERE / "logs"
CDP = "http://127.0.0.1:9222/json/version"
PY311 = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"


def _py() -> str:
    return PY311 if Path(PY311).is_file() else sys.executable


def cdp_alive() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(CDP, timeout=6) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
        return True, f"{d.get('Browser')} / {d.get('webSocketDebuggerUrl', '')[:40]}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {str(e)[:60]}"


def _tail_text(p: Path, n: int = 1500) -> str:
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
        return t[-n:] if len(t) > n else t
    except Exception:  # noqa: BLE001
        return ""


def _latest(pattern: str) -> Path | None:
    cand = sorted(LOG_DIR.glob(pattern), key=lambda x: x.stat().st_mtime, reverse=True)
    return cand[0] if cand else None


def _detach(args: list[str], log: Path) -> subprocess.Popen:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(log, "w", encoding="utf-8")  # noqa: SIM115
    flags = 0
    for nm in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS"):
        flags |= int(getattr(subprocess, nm, 0) or 0)
    try:
        return subprocess.Popen(args, cwd=str(HERE), stdout=fh, stderr=subprocess.STDOUT,
                                creationflags=flags)
    finally:
        try:
            fh.close()
        except Exception:  # noqa: BLE001
            pass


def _pid_file(name: str, data: dict) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        f = LOG_DIR / "colab-pids.json"
        rec = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        rec[name] = data
        f.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def run(cmd: str, can=None, tag: str = "", member: str = "") -> str:
    cmd = (cmd or "").strip()
    if not cmd:
        return "### colab\n[空指令]"
    if can is not None and not can(member, "colab"):
        return f"### colab {cmd}\n[无权限] 需要 colab 权限；找墨岩（CTO）开"

    parts = cmd.split(None, 2)
    sub = parts[0].lower()
    arg = cmd.split(None, 1)[1] if len(parts) > 1 else ""

    try:
        if sub == "status":
            alive, info = cdp_alive()
            lg = _latest("colab-relay-*.log") or (OUT_DIR / "relay_run.log")
            body = _tail_text(lg, 900) if lg and lg.is_file() else "(没有历史日志)"
            return (f"### colab status\nCDP={'在跑' if alive else '未开'}（{info}）\n"
                    f"档案={PROFILE.name} 已登录={'是' if PROFILE.is_dir() else '未知'}\n"
                    f"最近日志={lg.name if lg else '无'}\n```\n{body}\n```")

        if sub == "start":
            alive, info = cdp_alive()
            if alive:
                return f"### colab start\n[已就绪] CDP 在跑：{info}"
            # 直接拉浏览器进程，不经过 ps1：实测经 ps1 起的那次 6 秒后进程被回收，CDP 永远不就绪
            exe = next((p for p in CHROME_CANDIDATES if Path(p).is_file()), "")
            if not exe:
                return "### colab start\n[缺浏览器] 找不到 chrome.exe / msedge.exe"
            args = [exe, "--remote-debugging-port=9222", f"--user-data-dir={PROFILE}",
                    "--no-first-run", "--no-default-browser-check", "--new-window", "about:blank"]
            p = _detach(args, LOG_DIR / "colab-start.log")
            for _ in range(12):
                time.sleep(2)
                alive2, info2 = cdp_alive()
                if alive2:
                    break
            _pid_file("start", {"pid": p.pid, "exe": Path(exe).name,
                                "ts": time.strftime("%F %T"), "member": member})
            return (f"### colab start\npid={p.pid} 浏览器={Path(exe).name} "
                    f"CDP={'已就绪' if alive2 else '仍未就绪'}（{info2}）\n"
                    f"日志={LOG_DIR / 'colab-start.log'}\n"
                    + ("可以直接 `colab:relay`。" if alive2 else "没起来就 `colab:log` 看 start 日志。"))

        if sub == "stop":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
                                "Where-Object { $_.CommandLine -like '*colab_profile*' } | "
                                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=60)
            killed = [x for x in (r.stdout or "").split() if x.strip().isdigit()]
            return f"### colab stop\n已结束 {len(killed)} 个进程：{killed}"

        if sub == "relay":
            alive, info = cdp_alive()
            if not alive:
                return (f"### colab relay\n[前置不满足] CDP 未开（{info}）。"
                        f"先 `[[colab:start]]` 起浏览器，再跑接力。")
            if not RELAY.is_file():
                return f"### colab relay\n[缺脚本] {RELAY} 不存在"
            ts = time.strftime("%Y%m%d-%H%M%S")
            log = LOG_DIR / f"colab-relay-{ts}.log"
            args = [_py(), str(RELAY)]
            url = arg.strip().split()[0] if arg.strip().startswith("http") else ""
            if url:
                args.append(url)
            p = _detach(args, log)
            _pid_file(f"relay-{ts}", {"pid": p.pid, "url": url or "(默认)",
                                      "ts": ts, "member": member, "log": str(log)})
            time.sleep(20)
            alive_p = p.poll() is None
            body = _tail_text(log, 1200)
            return (f"### colab relay\npid={p.pid} 状态={'运行中' if alive_p else f'已退出({p.poll()})'}"
                    f" 目标={url or '默认 notebook'}\n日志={log}\n"
                    f"```\n{body or '(20 秒内无输出)'}\n```\n"
                    f"接力的正常节奏是：约 9 秒连上 T4 → Drive 挂载 → 开始跑 → 出现 RELAY_DONE。"
                    f"用 `colab:log` 继续看。")

        if sub == "keepalive":
            hours = arg.strip().split()[0] if arg.strip() else "12"
            if not KEEPALIVE.is_file():
                return f"### colab keepalive\n[缺脚本] {KEEPALIVE} 不存在"
            ts = time.strftime("%Y%m%d-%H%M%S")
            log = LOG_DIR / f"colab-keepalive-{ts}.log"
            p = _detach([_py(), str(KEEPALIVE), str(hours)], log)
            _pid_file(f"keepalive-{ts}", {"pid": p.pid, "hours": hours,
                                          "ts": ts, "member": member})
            time.sleep(12)
            body = _tail_text(log, 800)
            return (f"### colab keepalive\npid={p.pid} 时长={hours} 小时\n日志={log}\n"
                    f"```\n{body or '(12 秒内无输出)'}\n```")

        if sub == "log":
            n = int(arg.strip().split()[0]) if arg.strip().isdigit() else 1200
            lg = _latest("colab-relay-*.log")
            if not lg or not lg.is_file():
                lg = OUT_DIR / "relay_run.log"
            if not lg.is_file():
                return "### colab log\n[无日志] 还没跑过接力"
            return f"### colab log {lg.name}\n```\n{_tail_text(lg, n)}\n```"

        return (f"### colab {cmd}\n[不认识的子命令] 支持：status | start | stop | "
                f"relay [url] | keepalive [小时] | log [字数]")
    except Exception as e:  # noqa: BLE001
        return f"### colab {cmd}\n[失败] {type(e).__name__}: {str(e)[:200]}"