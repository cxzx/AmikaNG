import json
from collections import Counter
from pathlib import Path

REWRITE_TYPES = {"verb", "domain", "colloquial"}


def load_synonym_examples(path: Path, holdout_names: set[str]):
  data = json.loads(path.read_text(encoding="utf-8"))
  rows = data["examples"]

  if len(holdout_names) != 33:
    raise ValueError(
      f"Expected 33 holdout capabilities, got {len(holdout_names)}"
    )

  counts = Counter(
    (row["capability"], row["rewrite_type"])
    for row in rows
  )

  expected = {
    (name, rewrite_type)
    for name in holdout_names
    for rewrite_type in REWRITE_TYPES
  }

  if set(counts) != expected:
    raise ValueError("Missing or unexpected capability/rewrite pairs")

  if any(count != 1 for count in counts.values()):
    raise ValueError("Duplicate capability/rewrite pair")

  if len(rows) != 99:
    raise ValueError(f"Expected 99 prompts, got {len(rows)}")

  if any(not row["prompt"].strip() for row in rows):
    raise ValueError("Empty synonym prompt")

  return rows
