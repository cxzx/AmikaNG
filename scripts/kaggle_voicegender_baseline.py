#!/usr/bin/env python3
"""Deterministic voicegender baseline split utilities."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Mapping, Sequence


SEED = 340
SPLIT_RATIOS = (0.70, 0.15, 0.15)
BASELINE_NAME = "voicegender-named-audio-llm-zero-shot-v1"
PROMPT_VERSION = "voicegender-zero-shot-v1"
PRIMARY_METRIC = "accuracy"
BOOTSTRAP_RESAMPLES = 1000


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stratified_split(
    rows: Sequence[Mapping[str, object]],
    label_column: str,
    id_column: str,
    seed: int = SEED,
) -> dict[str, list[Mapping[str, object]]]:
    grouped: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    seen: set[str] = set()

    for row in rows:
        row_id = str(row[id_column])
        if row_id in seen:
            raise ValueError("Duplicate id in source rows: " + row_id)
        seen.add(row_id)
        grouped[str(row[label_column])].append(row)

    rng = random.Random(seed)
    result: dict[str, list[Mapping[str, object]]] = {
        "train": [],
        "validation": [],
        "frozen_test": [],
    }

    for label in sorted(grouped):
        label_rows = sorted(grouped[label], key=lambda row: str(row[id_column]))
        rng.shuffle(label_rows)
        count = len(label_rows)
        train_end = int(round(count * SPLIT_RATIOS[0]))
        validation_end = train_end + int(round(count * SPLIT_RATIOS[1]))
        result["train"].extend(label_rows[:train_end])
        result["validation"].extend(label_rows[train_end:validation_end])
        result["frozen_test"].extend(label_rows[validation_end:])

    for name in result:
        result[name].sort(key=lambda row: str(row[id_column]))
    return result


def read_csv(path: str | Path, id_column: str, label_column: str) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header")
        missing = [name for name in (id_column, label_column) if name not in reader.fieldnames]
        if missing:
            raise ValueError("Missing required columns: " + ", ".join(missing))
        return [dict(row) for row in reader]


def write_manifest(
    output_dir: str | Path,
    source_path: str | Path,
    id_column: str,
    label_column: str,
    splits: Mapping[str, Sequence[Mapping[str, object]]],
) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    source = Path(source_path)

    manifest = {
        "baseline": BASELINE_NAME,
        "seed": SEED,
        "source": str(source),
        "source_sha256": sha256_file(source),
        "id_column": id_column,
        "label_column": label_column,
        "prompt_version": PROMPT_VERSION,
        "primary_metric": PRIMARY_METRIC,
        "bootstrap": {
            "resamples": BOOTSTRAP_RESAMPLES,
            "confidence": 0.95,
        },
        "split_ratios": {
            "train": SPLIT_RATIOS[0],
            "validation": SPLIT_RATIOS[1],
            "frozen_test": SPLIT_RATIOS[2],
        },
        "frozen_test_reads_allowed": 1,
        "splits": {
            name: [str(row[id_column]) for row in rows]
            for name, rows in splits.items()
        },
    }

    manifest_path = output / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a reproducible voicegender split manifest")
    parser.add_argument("csv", help="Input CSV")
    parser.add_argument("--output", default="team/reports/kaggle_voicegender_baseline")
    parser.add_argument("--id-column", default="audio_id")
    parser.add_argument("--label-column", default="label")
    args = parser.parse_args(list(argv) if argv is not None else None)

    rows = read_csv(args.csv, args.id_column, args.label_column)
    splits = stratified_split(rows, args.label_column, args.id_column)
    manifest = write_manifest(
        args.output,
        args.csv,
        args.id_column,
        args.label_column,
        splits,
    )
    print(str(manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
