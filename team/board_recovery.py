"""看板阻塞恢复与会议派生任务清理（2026-12-28）。

背景：审核误杀 + 落盘报告 Path 序列化失败，让 47 条真实任务被写成 blocked；
每次 blocked 又触发 problem_meeting，参会成员按自治规则派生新任务，几小时内把
pending 堆到 130+。本脚本做一次可回滚的整理：
1) 备份 board.json 与归档被清理的派生任务；
2) blocked 任务全部重排为 pending，清掉驳回计数与 blocked_reason，保留原结果供重做参考；
3) 归档今天 09:00 之后由成员/会议自动派生、仍处于 pending 的 T 前缀任务（避免重复劳动）。
可重复执行（幂等：已恢复的 blocked 不会重复处理）。
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
BOARD = TEAM / "board.json"
ARCHIVE_DIR = TEAM / "archive"


def recover(board_path: Path = BOARD, archive_dir: Path = ARCHIVE_DIR,
            cutoff: str = "2026-12-28 09:00:00") -> dict:
    board_path = Path(board_path)
    raw = board_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    tasks = data.get("tasks", [])
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_dir.mkdir(parents=True, exist_ok=True)
    backup = archive_dir / f"board.backup-{stamp}.json"
    backup.write_text(raw, encoding="utf-8")

    requeued = []
    removed = []
    kept = []
    for t in tasks:
        status = str(t.get("status") or "")
        tid = t.get("id")
        created = str(t.get("created") or "")
        is_derived_pending = (
            status == "pending"
            and isinstance(tid, str)
            and tid.startswith("T")
            and created >= cutoff
        )
        if is_derived_pending:
            removed.append(t)
            continue
        if status == "blocked":
            old_reason = t.get("blocked_reason") or ""
            old_result = str(t.get("result") or "")
            t["status"] = "pending"
            t["rejects"] = 0
            t["fail_retries"] = 0
            t["tries"] = 0
            for k in ("blocked_reason", "started", "finished"):
                t.pop(k, None)
            t["recovered_from_blocked"] = {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "reason": old_reason,
                "result_head": old_result[:600],
            }
            t["result"] = ("== 阻塞恢复重排 ==\n原阻塞原因：" + (old_reason or "未填写")
                           + "；已修复审核误杀/落盘序列化问题，本周重新执行原任务。")
            requeued.append(tid)
        kept.append(t)

    data["tasks"] = kept
    data["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    data["recovery_note"] = (f"2026-12-28 看板恢复：重排 blocked {len(requeued)} 条，"
                             f"归档会议派生 pending {len(removed)} 条，备份 {backup.name}")
    if removed:
        arch = archive_dir / f"derived_pending-{stamp}.json"
        arch.write_text(json.dumps(removed, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp = board_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(board_path)
    counts = {}
    for t in kept:
        counts[t.get("status", "?")] = counts.get(t.get("status", "?"), 0) + 1
    return {"requeued": len(requeued), "archived_derived": len(removed),
            "counts": counts, "backup": str(backup)}


if __name__ == "__main__":
    print(json.dumps(recover(), ensure_ascii=False, indent=2))