# -*- coding: utf-8 -*-
"""导出本机自研语料 + 教师示范 → P1 云训练 jsonl（零成本本地步骤）。

输出：data/p1/corpus_train.jsonl / corpus_val.jsonl（不入库），
以及 tools/p1/seed_corpus.jsonl（小种子，入库供 Kaggle 首跑复现）。
个人身份/隐私不入语料（教师语料已脱敏为公开别名）。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import corpus as C
from amika_ng import supertrain as ST

OUT = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\data\p1")
SEED = Path(__file__).resolve().parent / "seed_corpus.jsonl"


def collect():
    pairs = list(getattr(C, "SEED_DIALOGUES", []))
    try:
        from amika_ng.selfmodel import corpus_ext as CE
        pairs += list(CE.extended_pairs())
    except Exception:
        pass
    pairs += [tuple(x) for x in ST.TEACHER_PAIRS]
    try:
        pairs += list(C.all_dialogues())
    except Exception:
        pass
    try:
        pairs = list(C.augment_pairs(pairs, max_variants=3))
    except Exception:
        pass
    seen, out = set(), []
    for p, r in pairs:
        if not isinstance(p, str) or not isinstance(r, str):
            continue
        k = (p.strip(), r.strip())
        if k in seen or not p.strip() or not r.strip():
            continue
        seen.add(k)
        out.append({"prompt": p.strip(), "response": r.strip()})
    return out


def main():
    rows = collect()
    random.Random(42).shuffle(rows)
    n_val = max(8, len(rows) // 10)
    val, train = rows[:n_val], rows[n_val:]
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("corpus_train.jsonl", train), ("corpus_val.jsonl", val)):
        (OUT / name).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in data) + "\n",
                                encoding="utf-8")
    SEED.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")
    print(json.dumps({"total": len(rows), "train": len(train), "val": len(val),
                      "seed": str(SEED), "out": str(OUT)}, ensure_ascii=False))


if __name__ == "__main__":
    main()