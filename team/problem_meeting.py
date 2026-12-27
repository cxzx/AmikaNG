"""问题先开会：团队遇到问题自己组会定，不把问题上抛。

任何一类问题都可以调 convene(topic, panel, sig)：
  · 同一 signature 默认 12 小时内只开一次（防止开会本身变成烧钱大户）
  · 组会在后台起独立进程，不阻塞调度循环
  · 纪要在 team/meetings/，决议里的 [[task:...]] 由 autonomy.act 当场执行

CLI：
    python problem_meeting.py --topic "议题" --panel moyan,jiran,bailu --sig reject:T123
    python problem_meeting.py --topic "议题" --panel moyan --sig x --dry-run
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
DATA = TEAM / "data"
JOURNAL = TEAM / "logs" / "journal.jsonl"
PYW = Path(r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe")

DEFAULT_CONVENER = "mingshu"
DEFAULT_PANEL = ["mingshu", "moyan", "jiran"]
DETACHED = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def _stamp_path(sig: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in sig)[:60] or "topic"
    return DATA / f"meet_done_{safe}.json"


def cooling(sig: str, hours: float = 12) -> bool:
    p = _stamp_path(sig)
    try:
        last = json.loads(p.read_text(encoding="utf-8")).get("ts", "")
        return bool(last) and datetime.now() - datetime.fromisoformat(last) < timedelta(hours=hours)
    except Exception:  # noqa: BLE001
        return False


def _mark(sig: str, payload: dict) -> None:
    p = _stamp_path(sig)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **payload},
                            ensure_ascii=False), encoding="utf-8")


MAX_CONCURRENT = 2  # 同时最多两场会：8 场并发会把模型通道堵死（实测单次派活从 26s 涨到 1493s）


def _running_meetings() -> int:
    """数一下当前有几场会在跑（按进程命令行匹配，拿不到就按 0 处理）。"""
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' or Name='python.exe'\" | "
              "Where-Object { $_.CommandLine -match 'problem_meeting.py' } | "
              "Measure-Object | Select-Object -ExpandProperty Count")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=25)
        return int((r.stdout or "0").strip() or 0)
    except Exception:  # noqa: BLE001
        return 0


def convene(topic: str, panel: list[str] | None = None, sig: str = "",
            cooldown_h: float = 12, convener: str = DEFAULT_CONVENER) -> str:
    """后台开一次会。返回一句话说明（是否真的开了）。"""
    panel = panel or DEFAULT_PANEL
    sig = sig or topic[:40]
    if cooling(sig, cooldown_h):
        journal("meeting_skip_cooldown", sig=sig[:80], topic=topic[:80])
        return f"（同类问题 {cooldown_h:g}h 内已开过会，跳过：{sig}）"
    running = _running_meetings()
    if running >= MAX_CONCURRENT:
        journal("meeting_skip_overload", sig=sig[:80], running=running, topic=topic[:80])
        return (f"（已有 {running} 场会在跑，先不开——并发会把模型通道堵死；"
                f"这条议题先挂 pending，等会散了再开：{topic[:40]}）")
    _mark(sig, {"state": "spawned", "topic": topic[:160]})
    args = [str(PYW), str(Path(__file__).resolve()), "--topic", topic,
            "--panel", ",".join(panel), "--sig", sig, "--convener", convener, "--run"]
    try:
        subprocess.Popen(args, cwd=str(TEAM), creationflags=DETACHED, close_fds=True)
    except Exception as exc:  # noqa: BLE001
        journal("meeting_spawn_fail", sig=sig[:80], err=str(exc)[:160])
        return f"（组会进程启动失败：{exc}）"
    journal("meeting_spawned", sig=sig[:80], topic=topic[:120], panel=panel)
    return f"（已按规矩组会：{topic[:60]}，参会 {'、'.join(panel)}）"


def run_meeting(topic: str, panel: list[str], sig: str, convener: str) -> int:
    sys.path.insert(0, str(TEAM))
    import autonomy as A

    t0 = time.time()
    try:
        path = A.meet(topic, panel, convener, rounds=1)
    except Exception as exc:  # noqa: BLE001
        journal("meeting_fail", sig=sig[:80], err=str(exc)[:200])
        _mark(sig, {"state": "failed", "err": str(exc)[:200]})
        return 1
    _mark(sig, {"state": "done", "minutes": str(path), "topic": topic[:160]})
    journal("meeting_done", sig=sig[:80], minutes=str(path), seconds=round(time.time() - t0, 1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--panel", default=",".join(DEFAULT_PANEL))
    ap.add_argument("--sig", default="")
    ap.add_argument("--convener", default=DEFAULT_CONVENER)
    ap.add_argument("--cooldown", type=float, default=12)
    ap.add_argument("--run", action="store_true", help="内部用：真的把会开完")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    panel = [p.strip() for p in a.panel.split(",") if p.strip()]
    sig = a.sig or a.topic[:40]
    if a.dry_run:
        print(f"议题：{a.topic}\n召集：{a.convener}\n参会：{panel}\n冷却({a.cooldown}h)中：{cooling(sig, a.cooldown)}")
        return 0
    if a.run:
        return run_meeting(a.topic, panel, sig, a.convener)
    print(convene(a.topic, panel, sig, a.cooldown, a.convener))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())