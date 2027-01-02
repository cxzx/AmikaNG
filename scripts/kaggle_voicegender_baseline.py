#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


DEFAULT_PROMPT = (
    "Classify the named audio clip as male or female.\n"
    "Return exactly one label: male or female.\n"
    "Do not include explanations.\n"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stratified_split(
    rows: list[dict[str, str]],
    label_column: str,
    id_column: str,
    seed: int,
) -> dict[str, list[dict[str, str]]]:
    labels: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen_ids: set[str] = set()

    for index, row in enumerate(rows):
        row_id = row[id_column].strip() if id_column in row else str(index)
        if not row_id:
            raise ValueError(f"empty stable ID at input row {index + 2}")
        if row_id in seen_ids:
            raise ValueError(f"duplicate stable ID: {row_id}")
        seen_ids.add(row_id)

        label = row[label_column].strip()
        if not label:
            raise ValueError(f"empty label for ID {row_id}")
        labels[label].append(row)

    for label, members in labels.items():
        if len(members) < 7:
            raise ValueError(
                f"label {label!r} has {len(members)} rows; at least 7 are required"
            )

    splits = {
        "train": [],
        "val": [],
        "test_frozen": [],
    }
    rng = random.Random(seed)

    for label in sorted(labels):
        members = list(labels[label])
        rng.shuffle(members)
        test_count = max(1, len(members) * 3 // 20)
        val_count = max(1, len(members) * 3 // 20)
        train_count = len(members) - test_count - val_count
        if train_count < 1:
            raise ValueError(f"label {label!r} cannot produce a non-empty train split")

        splits["test_frozen"].extend(members[:test_count])
        splits["val"].extend(members[test_count:test_count + val_count])
        splits["train"].extend(members[test_count + val_count:])
    return splits


def write_split(
    path: Path,
    fieldnames: Iterable[str],
    rows: Iterable[dict[str, str]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_manifest(
    input_path: Path,
    prompt_path: Path | None,
    prompt_text: str,
    id_column: str,
    label_column: str,
    seed: int,
    rows: list[dict[str, str]],
    splits: dict[str, list[dict[str, str]]],
) -> dict[str, object]:
    label_counts = Counter(row[label_column].strip() for row in rows)
    split_label_counts = {
        split_name: dict(Counter(row[label_column].strip() for row in split_rows))
        for split_name, split_rows in splits.items()
    }
    return {
        "baseline": "voicegender-named-audio-llm-zero-shot-v1",
        "prompt_version": "audio-gender-v1",
        "prompt_sha256": sha256_text(prompt_text),
        "prompt_source": str(prompt_path) if prompt_path else "<built-in>",
        "temperature": 0,
        "seed": seed,
        "source_file": str(input_path),
        "source_sha256": sha256_file(input_path),
        "id_column": id_column,
        "label_column": label_column,
        "total_rows": len(rows),
        "label_counts": dict(sorted(label_counts.items())),
        "split_ratios": {"train": 0.70, "val": 0.15, "test_frozen": 0.15},
        "split_row_counts": {
            split_name: len(split_rows)
            for split_name, split_rows in splits.items()
        },
        "split_label_counts": split_label_counts,
        "primary_metric": "macro_f1",
        "secondary_metrics": ["balanced_accuracy", "accuracy"],
        "frozen_test_policy": "read only for the final single evaluation",
        "status": "split-ready; no model run has been measured",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create a deterministic stratified voicegender baseline split."
    )
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--id-column", default="audio_id")
    parser.add_argument("--label-column", default="label")
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("out/kaggle-voicegender"))
    parser.add_argument("--seed", type=int, default=340)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = args.input.resolve()
    if not input_path.is_file():
        raise SystemExit(f"input file not found: {input_path}")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = args.prompt_file.resolve() if args.prompt_file else None
    if prompt_path:
        if not prompt_path.is_file():
            raise SystemExit(f"prompt file not found: {prompt_path}")
        prompt_text = prompt_path.read_text(encoding="utf-8")
        shutil.copyfile(prompt_path, args.output_dir / "audio-gender-v1.txt")
    else:
        prompt_text = DEFAULT_PROMPT
        (args.output_dir / "audio-gender-v1.txt").write_text(
            prompt_text,
            encoding="utf-8",
        )

    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise SystemExit("input CSV has no header")
        missing = [
            name
            for name in (args.id_column, args.label_column)
            if name not in reader.fieldnames
        ]
        if missing:
            raise SystemExit("missing required CSV columns: " + ", ".join(missing))
        fieldnames = list(reader.fieldnames)
        rows = list(reader)

    splits = stratified_split(rows, args.label_column, args.id_column, args.seed)
    manifest = build_manifest(
        input_path,
        prompt_path,
        prompt_text,
        args.id_column,
        args.label_column,
        args.seed,
        rows,
        splits,
    )

    for split_name, split_rows in splits.items():
        write_split(args.output_dir / f"{split_name}.csv", fieldnames, split_rows)

    manifest_path = args.output_dir / "baseline_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "manifest": str(manifest_path.resolve()),
        "seed": args.seed,
        "rows": len(rows),
        "split_row_counts": manifest["split_row_counts"],
        "primary_metric": "macro_f1",
        "status": "split-ready",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
