"""预算超支自动组会：把钱烧超了这件事交给团队自己开会定规则。

由 mcy_wallet.py 在「今日实花 > 1.5 倍日额度」时自动拉起（12 小时冷却），
也可以手动跑：
    python budget_review.py                # 按今天真实账单组会
    python budget_review.py --dry-run      # 只打印议题不组会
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
WALLET = TEAM / "data" / "muchenyun_wallet.json"
COOLDOWN = TEAM / "data" / "budget_meeting_last.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"
PYW = Path(r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe")

CONVENER = "mingshu"
PANEL = ["mingshu", "moyan", "jiran", "changeng", "yunchi"]


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def wallet() -> dict:
    try:
        return json.loads(WALLET.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def cooldown_ok(hours: float = 12) -> bool:
    try:
        last = json.loads(COOLDOWN.read_text(encoding="utf-8")).get("ts", "")
        if not last:
            return True
        return datetime.now() - datetime.fromisoformat(last) > timedelta(hours=hours)
    except Exception:  # noqa: BLE001
        return True


def build_topic(w: dict) -> str:
    bal = w.get("balance_yuan")
    spent = w.get("today_actual_cost")
    budget = w.get("daily_budget_yuan")
    top = (w.get("models") or [{}])[0]
    parts = ["预算超支定规则"]
    if bal is not None:
        parts.append(f"余额¥{bal:.2f}要撑到2027-01-31")
    if spent is not None and budget:
        parts.append(f"今日实花¥{spent:.2f}/额度¥{budget:.2f}")
    if top.get("model"):
        parts.append(f"最大开销{top['model']}¥{top.get('actual_cost')}")
    return "：".join(parts)[:180]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    w = wallet()
    topic = build_topic(w)
    if not a.force and not cooldown_ok():
        print("冷却中，跳过组会")
        return 0
    if a.dry_run:
        print("议题:", topic)
        print("召集:", CONVENER, "参会:", PANEL)
        return 0

    sys.path.insert(0, str(TEAM))
    import autonomy as A

    t0 = time.time()
    try:
        path = A.meet(topic, PANEL, CONVENER, rounds=1)
    except Exception as exc:  # noqa: BLE001
        journal("budget_meeting_fail", err=str(exc)[:200])
        print("组会失败:", exc)
        return 1
    COOLDOWN.write_text(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"),
                                    "topic": topic, "minutes": str(path)}, ensure_ascii=False),
                        encoding="utf-8")
    journal("budget_meeting", topic=topic[:120], minutes=str(path), seconds=round(time.time() - t0, 1))
    print(f"纪要: {path}（{round(time.time() - t0, 1)}s）")
    return 0


def spawn() -> None:
    """给 mcy_wallet 用：后台拉一次组会，不阻塞余额同步。"""
    subprocess.Popen([str(PYW), str(Path(__file__).resolve())],
                     cwd=str(TEAM), creationflags=0x08000000, close_fds=True)


if __name__ == "__main__":
    raise SystemExit(main())