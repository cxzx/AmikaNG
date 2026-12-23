# -*- coding: utf-8 -*-
"""P1 扩展语料构建器（clean-room，只用仓内自研/已归档语料）。

来源：seed_corpus + supermodel/conversations + supermodel/web_corpus。
固定评测门 eval_gate 的 prompt 不进入训练/验证集，避免评测泄漏。
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_jsonl(path: Path):
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def collect(gate_prompts, gate_keys):
    sources = [
        (ROOT / "tools/p1/seed_corpus.jsonl", "prompt", "response", "seed"),
        (ROOT / "data/supermodel/conversations.jsonl", "user", "assistant", "conversations"),
        (ROOT / "data/supermodel/web_corpus/web_pairs.jsonl", "user", "assistant", "web"),
    ]
    seen, rows = set(), []
    skipped = 0
    for path, kp, kr, src in sources:
        for r in load_jsonl(path):
            p, a = r.get(kp), r.get(kr)
            if not isinstance(p, str) or not isinstance(a, str):
                skipped += 1
                continue
            p, a = p.strip(), a.strip()
            if not p or not a or len(p) > 1000 or len(a) > 4000:
                skipped += 1
                continue
            key = (p, a)
            if key in seen or key in gate_keys or p in gate_prompts:
                skipped += 1
                continue
            seen.add(key)
            rows.append({"prompt": p, "response": a, "source": src})
    return rows, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--val-ratio", type=float, default=0.1)
    a = ap.parse_args()

    gate = load_jsonl(ROOT / "tools/p1/eval_gate.jsonl")
    gate_prompts = {g["prompt"].strip() for g in gate if isinstance(g.get("prompt"), str)}
    gate_keys = {(g["prompt"].strip(), g["response"].strip()) for g in gate
                 if isinstance(g.get("prompt"), str) and isinstance(g.get("response"), str)}
    rows, skipped = collect(gate_prompts, gate_keys)
    random.Random(a.seed).shuffle(rows)
    n_val = max(32, int(len(rows) * a.val_ratio))
    val, train = rows[:n_val], rows[n_val:]
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in (("expanded_train.jsonl", train), ("expanded_val.jsonl", val)):
        (out / name).write_text(
            "\n".join(json.dumps({k: r[k] for k in ("prompt", "response")}, ensure_ascii=False)
                      for r in data) + "\n", encoding="utf-8")
    print(json.dumps({"total": len(rows), "train": len(train), "val": len(val),
                      "skipped": skipped, "sources": Counter(r["source"] for r in rows),
                      "out": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()