# -*- coding: utf-8 -*-
"""T276: classify recent dialogues into experience-issue categories.

Categories: irrelevant_answer / too_slow / tone_mismatch / interruption_loss.
Reads dialogue records (JSONL or plain text, one record per line/file) from a
directory or file, counts issues per record, prints a summary table.

Usage:
  python scripts/classify_dialog_issues.py <path> [--top N]

Each record is classified by keyword rules. Multi-label is allowed (one record
may hit several categories); counts are per-category record hits.

Exit codes: 0 ok, 2 bad input path.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from collections import Counter

CATEGORIES = ("irrelevant_answer", "too_slow", "tone_mismatch", "interruption_loss")

RULES = {
    # 答非所问：回复偏离提问意图
    "irrelevant_answer": (
        re.compile(r"(答非所问|答偏|所问非所答|离题|跑题)", re.I),
        re.compile(r"\b(off.?topic|misunderstood)\b", re.I),
    ),
    # 过慢：等待/超时/响应时长
    "too_slow": (
        re.compile(r"(太慢|过慢|等了|超时|响应慢|卡了很久|半天才回)", re.I),
        re.compile(r"\b(timeout|too slow|latency)\b", re.I),
    ),
    # 情绪不搭：语气与场景不符
    "tone_mismatch": (
        re.compile(r"(语气|情绪|太冷冰|太机械|态度|不耐烦|腔调|不搭)", re.I),
        re.compile(r"\b(tone|empathy|robotic)\b", re.I),
    ),
    # 打断丢失：用户打断后上下文/任务丢失
    "interruption_loss": (
        re.compile(r"(打断|中断后|忘了刚才|丢失(了)?(上下文|记忆|任务)|重头来)", re.I),
        re.compile(r"\b(interrupt|context loss|dropped)\b", re.I),
    ),
}


def to_epoch(value) -> float:
    """Best-effort timestamp normalization; returns 0.0 when unknown."""
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    try:
        return float(s)
    except ValueError:
        pass
    import datetime
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s[:19], fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def classify_text(text: str) -> list:
    hits = []
    for cat, patterns in RULES.items():
        if any(p.search(text) for p in patterns):
            hits.append(cat)
    return hits


def iter_records(path: Path):
    """Yield (source, text) for each record; supports .jsonl and plain text."""
    files = [path] if path.is_file() else sorted(
        p for p in path.rglob("*") if p.suffix in (".jsonl", ".txt", ".md") and p.is_file()
    )
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"warn: cannot read {f}: {exc}", file=sys.stderr)
            continue
        if f.suffix == ".jsonl":
            for i, line in enumerate(raw.splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    obj = None
                if isinstance(obj, dict):
                    text = " ".join(
                        str(obj.get(k, "")) for k in ("text", "content", "message", "reply")
                    )
                    yield f"{f.name}:{i}", text
                else:
                    yield f"{f.name}:{i}", line
        else:
            yield str(f), raw


def classify_file(path: Path) -> dict:
    counts = Counter({c: 0 for c in CATEGORIES})
    total = 0
    for _, text in iter_records(path):
        total += 1
        for cat in classify_text(text):
            counts[cat] += 1
    return {"total_records": total, "counts": dict(counts)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="classify dialogue experience issues")
    ap.add_argument("path", help="dialogue file or directory")
    ap.add_argument("--top", type=int, default=3, help="how many top issues to report")
    args = ap.parse_args(argv)

    path = Path(args.path)
    if not path.exists():
        print(f"error: path not found: {path}", file=sys.stderr)
        return 2

    result = classify_file(path)
    ranked = sorted(result["counts"].items(), key=lambda kv: -kv[1])
    print(f"records scanned: {result['total_records']}")
    print("category, hits")
    for cat, n in ranked:
        print(f"{cat}, {n}")
    print("top issues:")
    for cat, n in ranked[: args.top]:
        print(f"- {cat}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
