# -*- coding: utf-8 -*-
"""DUTY 探针 git_dirty：遍历拆分仓与主库，输出各仓 status --porcelain。
维护人：观澜（学术研究负责人） 2027-01-01
用法：python scripts/duty_gitdirty_guanlan.py
"""
from __future__ import annotations

import subprocess
import sys

REPOS = [
    r"D:\AmikaRepos\AmikaCore",
    r"D:\AmikaRepos\AmikaQinglong",
    r"D:\AmikaRepos\AmikaTeam",
    r"D:\AmikaRepos\AmikaAssistant",
    r"D:\AmikaRepos\AmikaDSH",
    r"D:\AmikaNG",
]


def main() -> int:
    rc_total = 0
    for repo in REPOS:
        print(f"== {repo} ==")
        try:
            proc = subprocess.run(
                ["git", "-C", repo, "status", "--porcelain"],
                capture_output=True, text=True, timeout=60,
            )
            out = proc.stdout.strip()
            print(out if out else "(clean)")
            if proc.returncode != 0:
                print(f"[stderr] {proc.stderr.strip()}")
                rc_total = 1
        except Exception as exc:  # noqa: BLE001
            print(f"[error] {exc}")
            rc_total = 1
    return rc_total


if __name__ == "__main__":
    sys.exit(main())
