# -*- coding: utf-8 -*-
"""board_health 探针安全取证脚本（格物，2026-12-31）。

修复历史驳回点（墨岩 REJECT：不限扩展名直接执行 = 任意文件执行风险）：
1. 候选仅限 *.py；
2. 执行前打印完整命令，要求人工/调度器确认（--yes 才放行）；
3. 递归仅限白名单目录，深度与数量有上限。
输出所有执行结果原文，供巡检报告直接引用；不缓存、不美化。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# 白名单：递归搜证的目录（仓库拆分口径，2026-12-28）
WHITELIST = [
    Path(r"D:\AmikaRepos\AmikaCore"),
    Path(r"D:\AmikaRepos\AmikaQinglong"),
    Path(r"D:\AmikaRepos\AmikaTeam"),
    Path(r"D:\AmikaRepos\AmikaAssistant"),
    Path(r"D:\AmikaNG"),
]
MAX_DEPTH = 4
MAX_CANDIDATES = 10
PY = sys.executable or "python"


def candidates() -> list[Path]:
    """在白名单目录内递归找 *.py 候选（限深度/数量），非白名单一律跳过。"""
    found: list[Path] = []
    for root in WHITELIST:
        if not root.is_dir():
            print(f"[skip] 不存在或不可访问: {root}")
            continue
        for p in root.rglob("*.py"):
            rel = p.relative_to(root)
            if len(rel.parts) > MAX_DEPTH:
                continue
            # 只认名字带 board_health 的探针脚本，避免误执行无关文件
            if "board_health" in p.stem.lower():
                found.append(p)
            if len(found) >= MAX_CANDIDATES:
                return found
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description="board_health 探针安全取证")
    ap.add_argument("--yes", action="store_true", help="跳过执行前确认（供调度器自动化）")
    ap.add_argument("--list-only", action="store_true", help="只列候选不执行")
    args = ap.parse_args()

    cands = candidates()
    print(f"候选探针脚本（仅 *.py，白名单内，共 {len(cands)} 个）:")
    for i, p in enumerate(cands):
        print(f"  [{i}] {p}")

    if args.list_only or not cands:
        if not cands:
            print("未找到任何 board_health 探针脚本——如实报告：探针载体缺失，巡检不通过。")
        return 0

    if not args.yes:
        print("\n即将执行上述脚本。确认无误请加 --yes 重跑；直接回车放弃。")
        try:
            input()
        except EOFError:
            return 1
        return 0

    rc_all = 0
    for p in cands:
        cmd = [PY, str(p)]
        print(f"\n=== 执行（已确认）===\n$ {PY} {p}")
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            print(r.stdout)
            if r.stderr:
                print("[stderr]", r.stderr)
            print(f"[exit] {r.returncode}")
            rc_all |= (0 if r.returncode == 0 else 1)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] {exc}")
            rc_all = 1
    return rc_all


if __name__ == "__main__":
    sys.exit(main())
