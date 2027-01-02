#!/usr/bin/env python3
"""Reproducible manifest and paired-bootstrap utilities."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, Sequence

SEED = 340
SPLIT_RATIOS = (0.70, 0.15, 0.15)
BASELINE_NAME = "voicegender-named-audio-llm-zero-shot-v1"
PROMPT_VERSION = "voicegender-zero-shot-v1"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if path.suffix.lower() == ".jsonl":
        rows: list[dict[str, str]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise ValueError(f"JSONL line {line_number} is not an object")
                rows.append({str(key): str(value[key]) for key in value})
        if not rows:
            raise ValueError("input has no rows")
        return list(rows[0]), rows

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header")
        return list(reader.fieldnames), list(reader)


def ordered_by_seed(values: Iterable[str], seed: int) -> list[str]:
    def rank(value: str) -> str:
        return sha256_bytes(f"{seed}\0{value}".encode("utf-8"))

    return sorted(set(values), key=lambda value: (rank(value), value))


def stratified_ids(
    rows: Sequence[dict[str, str]],
    id_column: str,
    label_column: str,
    seed: int,
) -> dict[str, str]:
    seen: set[str] = set()
    by_label: dict[str, list[str]] = defaultdict(list)

    for row in rows:
        record_id = row.get(id_column)
        label = row.get(label_column)
        if record_id is None or record_id == "":
            raise ValueError(f"missing value in id column: {id_column}")
        if label is None or label == "":
            raise ValueError(f"missing value in label column: {label_column}")
        if record_id in seen:
            raise ValueError(f"duplicate record id: {record_id}")
        seen.add(record_id)
        by_label[label].append(record_id)

    assignment: dict[str, str] = {}
    for label in sorted(by_label):
        ids = ordered_by_seed(by_label[label], seed)
        train_count = int(len(ids) * SPLIT_RATIOS[0])
        validation_count = int(len(ids) * SPLIT_RATIOS[1])
        split_names = (
            ["train"] * train_count
            + ["validation"] * validation_count
            + ["frozen-test"] * (len(ids) - train_count - validation_count)
        )
        for record_id, split_name in zip(ids, split_names):
            assignment[record_id] = split_name
    return assignment


def write_manifest(
    input_path: Path,
    id_column: str,
    label_column: str,
    output_dir: Path,
) -> dict[str, object]:
    fields, rows = read_rows(input_path)
    if id_column not in fields:
        raise ValueError(f"id column not found: {id_column}")
    if label_column not in fields:
        raise ValueError(f"label column not found: {label_column}")

    assignment = stratified_ids(rows, id_column, label_column, SEED)
    label_by_id = {row[id_column]: row[label_column] for row in rows}
    output_dir.mkdir(parents=True, exist_ok=True)
    output_files: dict[str, Path] = {}

    for split_name in ("train", "validation", "frozen-test"):
        path = output_dir / f"{split_name}.csv"
        output_files[split_name] = path
        ids = [value for value in assignment if assignment[value] == split_name]
        ids.sort(key=lambda value: sha256_bytes(f"{SEED}\0{value}".encode("utf-8")))
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=[id_column, label_column])
            writer.writeheader()
            for record_id in ids:
                writer.writerow(
                    {id_column: record_id, label_column: label_by_id[record_id]}
                )

    split_counts = Counter(assignment.values())
    result: dict[str, object] = {
        "baseline": BASELINE_NAME,
        "prompt_version": PROMPT_VERSION,
        "seed": SEED,
        "ratios": {"train": 0.70, "validation": 0.15, "frozen-test": 0.15},
        "input": str(input_path),
        "input_sha256": sha256_file(input_path),
        "input_rows": len(rows),
        "id_column": id_column,
        "label_column": label_column,
        "counts": dict(sorted(split_counts.items())),
        "files": {
            name: {"path": str(path), "sha256": sha256_file(path)}
            for name, path in output_files.items()
        },
        "frozen_test_locked": True,
        "frozen_test_sealed": False,
    }

    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest_hash_path = output_dir / "manifest.sha256"
    manifest_hash_path.write_text(
        sha256_file(manifest_path) + "\n",
        encoding="ascii",
    )
    result["manifest_sha256"] = sha256_file(manifest_path)
    return result


def read_pairs(path: Path) -> list[tuple[str, str]]:
    if path.suffix.lower() == ".jsonl":
        pairs: list[tuple[str, str]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                pairs.append((str(row["truth"]), str(row["prediction"])))
        return pairs

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"truth", "prediction"} <= set(reader.fieldnames):
            raise ValueError("predictions CSV requires truth and prediction columns")
        return [(row["truth"], row["prediction"]) for row in reader]


def paired_bootstrap(
    pairs: Sequence[tuple[str, str]],
    repetitions: int,
    seed: int,
) -> dict[str, object]:
    if not pairs:
        raise ValueError("predictions contain no rows")
    rng = random.Random(seed)
    samples: list[float] = []

    for _ in range(repetitions):
        correct = 0
        for _ in range(len(pairs)):
            truth, prediction = pairs[rng.randrange(len(pairs))]
            correct += truth == prediction
        samples.append(correct / len(pairs))

    samples.sort()
    lower_index = int((len(samples) - 1) * 0.025)
    upper_index = int((len(samples) - 1) * 0.975)
    return {
        "metric": "accuracy",
        "n": len(pairs),
        "bootstrap_repetitions": repetitions,
        "seed": seed,
        "lower_95": samples[lower_index],
        "upper_95": samples[upper_index],
        "point_estimate": (
            sum(truth == prediction for truth, prediction in pairs) / len(pairs)
        ),
    }


def verify_frozen_seal(seal_path: Path) -> dict[str, object]:
    seal = json.loads(seal_path.read_text(encoding="utf-8"))
    required = {"manifest_sha256", "frozen_test_sha256", "frozen_test_rows"}
    missing = required - set(seal)
    if missing:
        raise ValueError("freeze seal missing fields: " + ", ".join(sorted(missing)))
    if seal.get("sealed") is not True:
        raise ValueError("freeze seal is not marked sealed=true")
    return seal


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    manifest = subparsers.add_parser("manifest")
    manifest.add_argument("--input", required=True, type=Path)
    manifest.add_argument("--id-column", required=True)
    manifest.add_argument("--label-column", required=True)
    manifest.add_argument("--output-dir", required=True, type=Path)

    bootstrap = subparsers.add_parser("bootstrap")
    bootstrap.add_argument("--predictions", required=True, type=Path)
    bootstrap.add_argument("--output", required=True, type=Path)

    frozen = subparsers.add_parser("frozen-eval")
    frozen.add_argument("--predictions", required=True, type=Path)
    frozen.add_argument("--seal", required=True, type=Path)
    frozen.add_argument("--output", required=True, type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "manifest":
            result = write_manifest(
                args.input,
                args.id_column,
                args.label_column,
                args.output_dir,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            if args.command == "frozen-eval":
                verify_frozen_seal(args.seal)
            pairs = read_pairs(args.predictions)
            result = paired_bootstrap(pairs, 1000, SEED)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
