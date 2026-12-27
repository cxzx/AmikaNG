"""医学语料切分：训练 1,325 篇 / 留出 40 篇（留出集只用于评测，绝不进训练）。

留出集不能随机抽样后还留在训练里，所以这里输出两个独立文件：
  data/corpus_papers/medical_train.jsonl
  data/corpus_papers/medical_test.jsonl   (40 篇，冻结)
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "corpus_papers" / "medical_zh.jsonl"
TRAIN = ROOT / "data" / "corpus_papers" / "medical_train.jsonl"
TEST = ROOT / "data" / "corpus_papers" / "medical_test.jsonl"
HOLD_OUT = 40
SEED = 20261227


def main() -> int:
    rows = []
    for line in SRC.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    print("读入", len(rows))
    keep = []
    for r in rows:
        text = str(r.get("abstract") or r.get("text") or "").strip()
        if len(text) < 120:          # 太短的摘要切不出可训练续写对
            continue
        r["abstract"] = text
        keep.append(r)
    print("长度合格", len(keep))
    rng = random.Random(SEED)
    rng.shuffle(keep)
    test, train = keep[:HOLD_OUT], keep[HOLD_OUT:]
    for path, data in ((TRAIN, train), (TEST, test)):
        with path.open("w", encoding="utf-8") as f:
            for r in data:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    st = {
        "held_out": len(test),
        "train": len(train),
        "train_chars": sum(len(r["abstract"]) for r in train),
        "test_chars": sum(len(r["abstract"]) for r in test),
        "seed": SEED,
        "note": "留出集只测不训；切分口径：摘要长度>=120 字",
    }
    (ROOT / "data" / "corpus_papers" / "medical_split.json").write_text(
        json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())