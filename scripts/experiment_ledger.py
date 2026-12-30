# -*- coding: utf-8 -*-
"""T219 实验台账扫描骨架：扫描 experiments/ 与 team/logs/，输出本周实验台账 Markdown。

不臆填数字：只登记能找到真实产物文件的条目，缺失字段一律写「待核实」。
用法：python scripts/experiment_ledger.py --week 2026W53 [--out docs/team/EXPERIMENT-LEDGER.md]
"""
from __future__ import annotations

import argparse
from pathlib import Path
from datetime import datetime, timedelta

CANDIDATE_DIRS = ("experiments", "team/logs", "team/out")
MD_HEAD = "# 实验台账（自动扫描）\n\n> 生成时间：{now}；范围：{week}\n\n" \
          "| 产物文件 | 修改时间 | 假设 | 结果 | 下一步 |\n|---|---|---|---|---|\n"


def iter_recent_files(root: Path, days: int = 7):
    cutoff = datetime.now() - timedelta(days=days)
    for d in CANDIDATE_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in (".md", ".json", ".log", ".jsonl", ".py"):
                try:
                    mtime = datetime.fromtimestamp(p.stat().st_mtime)
                except OSError:
                    continue
                if mtime >= cutoff:
                    yield p, mtime


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default=datetime.now().strftime("%YW%W"))
    ap.add_argument("--out", default="docs/team/EXPERIMENT-LEDGER.md")
    ap.add_argument("--root", default=".")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    rows = []
    for p, mtime in sorted(iter_recent_files(root), key=lambda t: -t[1].timestamp()):
        rows.append(f"| `{p.relative_to(root)}` | {mtime:%Y-%m-%d %H:%M} | 待核实 | 待实测（读产物原文） | 待核实 |")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        MD_HEAD.format(now=datetime.now().isoformat(timespec="seconds"), week=args.week)
        + "\n".join(rows) + ("\n" if rows else "\n（范围内无产物文件）\n"),
        encoding="utf-8",
    )
    print(f"wrote {out} rows={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
