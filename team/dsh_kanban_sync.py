"""把 AmikaTest/team/board.json 的任务同步成 DSH NEXT「任务看板」里的一列。

为什么需要：DSH 内置看板（dsh-super-kanban）只认自己的 state.json，并按「工作区」归类；
青龙组的 561 张任务在 team/board.json，看板默认工作区是空的 default-workspace，
所以界面上永远是 0 项。

做法：
1) 在 super-kanban 里登记一个工作区「青龙研发组」，路径指向 AmikaTest\\team；
2) 把 board.json 的任务映射成看板任务（status: 待办/进行中/受阻/完成/待复核）；
3) 去掉上一轮同步过、但团队里已经删掉的条目；
4) 不动 DSH 自己扫出来的任务（creationSource 不是 amika-team 的一律保留）。

用法（改完 state.json 要重启 DSH 才看得见）：
    python team\\dsh_kanban_sync.py            # 同步
    python team\\dsh_kanban_sync.py --dry      # 只看会写什么
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

TEAM_DIR = Path(__file__).resolve().parent
BOARD_JSON = TEAM_DIR / "board.json"
DSH_ROOT = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
STATE_JSON = DSH_ROOT / "storages" / "super-kanban" / "state.json"
WORKSPACE_JSON = DSH_ROOT / "storages" / "workspace.json"
BACKUP_DIR = DSH_ROOT / "storages" / "super-kanban" / "backups"

WS_ID = "ws_amika_team"
WS_TITLE = "青龙研发组"
TEAM_PATH = str(TEAM_DIR)

# team 状态 → 看板状态
STATUS_MAP = {
    "done": "done",
    "doing": "in_progress",
    "blocked": "blocked",
    "review": "review",
    "pending": "todo",
    "todo": "todo",
    "running": "in_progress",
    "failed": "blocked",
}
PRIORITY_MAP = {0: "P0", 1: "P1", 2: "P2", 3: "P3"}


def load(path: Path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback


def backup(path: Path) -> str | None:
    if not path.exists():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dst = BACKUP_DIR / f"{path.name}.bak-amikateam-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(path, dst)
    return dst.name


def to_task(t: dict, now_ms: int) -> dict:
    tid = str(t.get("id") or "")
    title = str(t.get("title") or tid or "未命名任务")
    status = STATUS_MAP.get(str(t.get("status") or "pending"), "todo")
    owner = str(t.get("owner") or "")
    detail = str(t.get("detail") or "")
    result = str(t.get("result") or "")
    pr = t.get("priority", 2)
    try:
        priority = PRIORITY_MAP.get(int(pr), "P2")
    except Exception:
        priority = "P2"
    goal_text = title
    tags = [f"T{tid}" if not tid.startswith("T") else tid]
    if owner:
        tags.append(owner)
    key_facts = []
    if detail:
        key_facts.append({
            "id": f"k_{tid}_0",
            "text": detail[:600],
            "kind": "goal",
            "sessionId": "amika-team",
            "seq": 0,
        })
    if result:
        key_facts.append({
            "id": f"k_{tid}_1",
            "text": result[:600],
            "kind": "status",
            "sessionId": "amika-team",
            "seq": 1,
        })
    return {
        "id": f"amk_{tid}",
        "title": title,
        "goal": {"text": goal_text, "status": "done" if status == "done" else "active", "source": "amika-team"},
        "status": status,
        "progress": 100 if status == "done" else (50 if status == "in_progress" else 0),
        "attention": "review" if status == "review" else ("blocked" if status == "blocked" else "none"),
        "completionBasis": result[:300] if result else None,
        "priority": priority,
        "tags": tags,
        "origin": "auto",
        "creationSource": "amika-team",
        "projectId": None,
        "workspaceId": WS_ID,
        "workspaceTitle": WS_TITLE,
        "workspacePath": TEAM_PATH,
        "sessions": [],
        "primarySessionId": None,
        "keyFacts": key_facts,
        "subtasks": [],
        "artifacts": [],
        "issues": [],
        "nextSteps": [],
        "milestones": [],
        "evidence": [],
        "owner": owner,
        "createdAt": now_ms,
        "updatedAt": now_ms,
        "sourceRef": tid,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    board = load(BOARD_JSON, None)
    if not board:
        print(f"读不到团队看板：{BOARD_JSON}")
        return 2
    team_tasks = board.get("tasks") or []

    state = load(STATE_JSON, None)
    if state is None:
        print(f"读不到 DSH 看板状态：{STATE_JSON}")
        return 3

    now_ms = int(time.time() * 1000)

    # 1) 工作区登记
    workspaces = state.setdefault("workspaces", [])
    ws = next((w for w in workspaces if w.get("id") == WS_ID), None)
    if ws is None:
        ws = {
            "id": WS_ID,
            "title": WS_TITLE,
            "path": TEAM_PATH,
            "sessionCount": 0,
            "included": True,
            "lastActivityAt": now_ms,
            "source": "manual",
        }
        workspaces.append(ws)
    else:
        ws.update(title=WS_TITLE, path=TEAM_PATH, included=True, lastActivityAt=now_ms)

    # 2) 任务同步
    tasks = state.setdefault("tasks", [])
    kept = [t for t in tasks if t.get("creationSource") != "amika-team"]
    imported = [to_task(t, now_ms) for t in team_tasks]
    state["tasks"] = kept + imported
    state["savedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

    counts = {}
    for t in imported:
        counts[t["status"]] = counts.get(t["status"], 0) + 1

    print(f"团队任务 {len(team_tasks)} 张 → 看板 {counts}")
    print(f"保留 DSH 自扫任务 {len(kept)} 张")

    if args.dry:
        print("dry-run：未写盘")
        return 0

    for p in (STATE_JSON, WORKSPACE_JSON):
        name = backup(p)
        if name:
            print(f"备份 {p.name} → {name}")

    STATE_JSON.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    # 3) 把默认工作区指到青龙研发组（原来指向一个不存在的工作区 id，界面显示 default-workspace 0 项）
    wsp = load(WORKSPACE_JSON, None)
    if isinstance(wsp, dict):
        glob = wsp.setdefault("global", {})
        ids = set(glob.get("workspaceIds") or [])
        ids.add(WS_ID)
        glob["workspaceIds"] = sorted(ids)
        glob["defaultWorkspaceId"] = WS_ID
        WORKSPACE_JSON.write_text(json.dumps(wsp, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"默认工作区 → {WS_TITLE}")

    print("完成。重启 DSH 后生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())