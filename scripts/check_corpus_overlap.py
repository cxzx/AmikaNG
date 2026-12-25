import argparse
import json
import unicodedata
from pathlib import Path


def normalize(text):
  return " ".join(
    unicodedata.normalize("NFKC", text)
    .strip()
    .split()
  )


def load(path):
  return [
    normalize(line)
    for line in Path(path).read_text(
      encoding="utf-8-sig"
    ).splitlines()
    if normalize(line)
  ]


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument("--train", required=True)
  parser.add_argument("--gate", required=True)
  args = parser.parse_args()

  train = load(args.train)
  gate = load(args.gate)

  train_set = set(train)
  gate_set = set(gate)

  overlap = train_set & gate_set
  rate = len(overlap) / len(train_set) if train_set else 0

  result = {
    "train_rows": len(train),
    "train_unique": len(train_set),
    "gate_rows": len(gate),
    "overlap_count": len(overlap),
    "overlap_rate": rate,
    "overlap_rate_percent": round(rate * 100, 4),
    "target_10000_met": len(train_set) >= 10000,
  }

  print(json.dumps(result, indent=2, ensure_ascii=False))

  if overlap or len(train_set) < 10000:
    raise SystemExit(1)


if __name__ == "__main__":
  main()
