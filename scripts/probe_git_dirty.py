# -*- coding: utf-8 -*-
"""git_dirty 探针：逐仓 git status --porcelain，结果落盘 team/probes/。

判定：空输出=PASS（清洁）；非空=FAIL（列文件）；git 报错=FAIL。
空结果显式处理，不静默通过。用法：python scripts/probe_git_dirty.py
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPOS = [
    r"D:\AmikaRepos\AmikaCore",
    r"D:\AmikaRepos\AmikaQinglong",
    r"D:\AmikaRepos\AmikaTeam",
    r"D:\AmikaRepos\AmikaAssistant",
    r"D:\AmikaRepos\AmikaDSH",
]
OUT_DIR = Path(r"D:\AmikaNG\team\probes")


def probe(repo: str) -> tuple[str, str]:
    """返回 (判定, 详情)。判定 PASS/FAIL。"""
    try:
        r = subprocess.run(
            ["git", "-C", repo, "status", "--porcelain"],
            capture_output=True, text=True, timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        return "FAIL", f"git 执行异常: {exc}"
    if r.returncode != 0:
        return "FAIL", f"git 返回码 {r.returncode}: {r.stderr.strip()}"
    out = r.stdout.strip()
    if not out:
        return "PASS", "(clean)"
    return "FAIL", out


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log = OUT_DIR / f"{stamp}-git_dirty.log"
    lines = [f"# git_dirty probe {stamp}"]
    fails = 0
    for repo in REPOS:
        verdict, detail = probe(repo)
        if verdict == "FAIL":
            fails += 1
        lines.append(f"[{verdict}] {repo}\n  {detail}")
    lines.append(f"# summary: {len(REPOS) - fails}/{len(REPOS)} PASS")
    log.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"log: {log}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
