# -*- coding: utf-8 -*-
"""召回命中率统计（任务 13 · 验收「下一步」部分）。

口径（冻结于 docs/recall_metrics_spec.md）：
- 数据源：team/journal/*.jsonl 里 action=recall 的行（字段：query、top_k、hits、ts）
- 命中定义：hits > 0 即算命中（宽松口径）；严格口径需人工标注，本轮不采
- 输出：team/recall_metrics_report.md，含总查询数、命中数、命中率、按 top_k 分桶命中率
- 无数据时输出空报告并标注「无样本」，不编造数字

用法（仓库根目录）：
  python scripts/recall_metrics.py
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
JOURNAL_DIR = REPO / "team" / "journal"
OUT = REPO / "team" / "recall_metrics_report.md"


def load_recall_rows(journal_dir: Path) -> tuple[list[dict], int]:
    """读所有 journal jsonl，抽 action=recall 的行。字段缺失的行跳过并计数。"""
    rows: list[dict] = []
    skipped = 0
    if not journal_dir.exists():
        return rows, skipped
    for fp in sorted(journal_dir.glob("*.jsonl")):
        for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if obj.get("action") != "recall":
                continue
            if not all(k in obj for k in ("query", "top_k", "hits")):
                skipped += 1
                continue
            rows.append(obj)
    return rows, skipped


def bucket_by_top_k(rows: list[dict]) -> dict[int, dict]:
    """按 top_k 分桶：每桶记 total 与 hit。"""
    buckets: dict[int, dict] = defaultdict(lambda: {"total": 0, "hit": 0})
    for r in rows:
        k = int(r["top_k"])
        buckets[k]["total"] += 1
        if int(r["hits"]) > 0:
            buckets[k]["hit"] += 1
    return dict(sorted(buckets.items()))


def render(rows: list[dict], skipped: int) -> str:
    lines = ["# 召回命中率周报（自动生成）", ""]
    if not rows:
        lines.append("无样本：journal 中暂无 action=recall 的记录，本报告不给出任何数字。")
        lines.append("")
        lines.append(f"- 解析失败/字段缺失行数：{skipped}")
        return "\n".join(lines) + "\n"

    total = len(rows)
    hits = sum(1 for r in rows if int(r["hits"]) > 0)
    rate = hits / total if total else 0.0
    lines.append(f"- 总查询数：{total}")
    lines.append(f"- 命中数（hits>0）：{hits}")
    lines.append(f"- 命中率：{rate:.2%}")
    lines.append(f"- 解析失败/字段缺失行数：{skipped}")
    lines.append("")
    lines.append("| top_k | 查询数 | 命中数 | 命中率 |")
    lines.append("|---|---|---|---|")
    for k, b in bucket_by_top_k(rows).items():
        r = b["hit"] / b["total"] if b["total"] else 0.0
        lines.append(f"| {k} | {b['total']} | {b['hit']} | {r:.2%} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    rows, skipped = load_recall_rows(JOURNAL_DIR)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(rows, skipped), encoding="utf-8")
    print(f"written: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
