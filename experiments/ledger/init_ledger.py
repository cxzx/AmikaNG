# -*- coding: utf-8 -*-
"""科研台账初始化 + 实验条件快照（board_health 巡检配套）。

用法：
    python experiments/ledger/init_ledger.py            # 建台账骨架 + 条件快照
    python experiments/ledger/init_ledger.py --check    # 只核对，不写盘
字段口径见同目录 ledger_template.md。
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "condition_snapshot.json"

REPOS = [
    r"D:\AmikaRepos\AmikaCore",
    r"D:\AmikaRepos\AmikaQinglong",
    r"D:\AmikaRepos\AmikaTeam",
    r"D:\AmikaRepos\AmikaAssistant",
    r"D:\AmikaRepos\AmikaDSH",
]

REQUIRED_FIELDS = ["exp_id", "date", "owner", "repo", "goal", "data",
                   "hyperparams", "compute", "metrics", "result",
                   "conclusion", "artifacts", "repro_cmd", "notes"]


def _git_head(repo: str) -> str:
    try:
        out = subprocess.run(["git", "-C", repo, "rev-parse", "--short=12", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else f"ERROR: {out.stderr.strip()}"
    except Exception as exc:  # noqa: BLE001
        return f"ERROR: {exc}"


def _git_dirty(repo: str) -> bool:
    try:
        out = subprocess.run(["git", "-C", repo, "status", "--porcelain"],
                             capture_output=True, text=True, timeout=10)
        return bool(out.stdout.strip()) if out.returncode == 0 else True
    except Exception:  # noqa: BLE001
        return True  # 取不到状态按可疑处理，不静默通过


def build_snapshot() -> dict:
    snap = {
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python_version": sys.version.split()[0],
        "repos": {},
    }
    for repo in REPOS:
        snap["repos"][repo] = {"head": _git_head(repo), "dirty": _git_dirty(repo)}
    return snap


def main() -> int:
    check = "--check" in sys.argv
    snap = build_snapshot()
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    bad = [r for r, v in snap["repos"].items() if v["head"].startswith("ERROR")]
    if bad:
        print(f"[WARN] 以下仓库 git 状态不可取（按未验证处理，不算 PASS）：{bad}")
    if check:
        print("[check] 仅核对，未写盘")
        return 0
    SNAPSHOT.write_text(json.dumps(snap, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    index = HERE / "index.md"
    if not index.exists():
        index.write_text(
            "# 台账索引（一行一实验）\n\n| exp_id | date | repo | result | artifacts |\n"
            "|---|---|---|---|---|\n", encoding="utf-8")
        (HERE / "ledger_template.md").write_text(
            "见 docs/academic/DUTY-20270101-gewu-r2-board_health-科研台账巡检.md 附表口径\n",
            encoding="utf-8")
    print(f"[ok] 快照写入 {SNAPSHOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
