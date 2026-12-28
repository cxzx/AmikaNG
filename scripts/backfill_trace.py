#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T587: usage.jsonl / journal.jsonl -> logs/traces.jsonl 回填脚本。"""
import argparse
import json
import sys
from pathlib import Path


def _load(path):
    rows = []
    p = Path(path)
    if not p.exists():
        return rows
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue  # 跳过 CLIXML 等非 JSON 行
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def backfill(usage_path, journal_path, out_path):
    out = []
    seq = 0
    for r in _load(usage_path):
        seq += 1
        out.append({
            "trace_id": "usage-%s-%s-%06d" % (r.get("day", "?"), r.get("member", "?"), seq),
            "ts": r.get("ts"),
            "kind": "span",
            "name": "llm.usage",
            "member": r.get("member"),
            "model": r.get("model"),
            "prompt_tokens": r.get("prompt_tokens"),
            "completion_tokens": r.get("completion_tokens"),
            "total_tokens": r.get("total_tokens"),
            "cost_yuan": r.get("yuan"),
            "tag": r.get("tag"),
        })
    seq = 0
    for r in _load(journal_path):
        seq += 1
        out.append({
            "trace_id": "journal-%s-%06d" % (r.get("member", "?"), seq),
            "ts": r.get("ts"),
            "kind": "event",
            "name": r.get("event"),
            "seconds": r.get("seconds"),
            "out": r.get("out"),
            "tag": r.get("tag"),
        })
    out.sort(key=lambda x: x.get("ts") or "")
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for o in out:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--usage", default="team/logs/usage.jsonl")
    ap.add_argument("--journal", default="team/logs/journal.jsonl")
    ap.add_argument("--out", default="logs/traces.jsonl")
    args = ap.parse_args()
    rows = backfill(args.usage, args.journal, args.out)
    print("backfilled %d traces -> %s" % (len(rows), args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
