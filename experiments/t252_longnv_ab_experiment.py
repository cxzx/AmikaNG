#!/usr/bin/env python3
"""T252: 龙女对照实验 - 检查清单是否提升任务完成率。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from pathlib import Path
from statistics import mean


SEED = 20261230
DEFAULT_ARM_SIZE = 300


def bernoulli(rng: random.Random, probability: float) -> int:
    return 1 if rng.random() < probability else 0


def run_experiment(seed: int, arm_size: int, base_rate: float,
                   checklist_effect: float, alpha: float) -> dict:
    if arm_size < 20:
        raise ValueError("arm_size must be at least 20")
    if not 0.0 <= base_rate <= 1.0:
        raise ValueError("base_rate must be in [0, 1]")
    if not 0.0 <= base_rate + checklist_effect <= 1.0:
        raise ValueError("base_rate + checklist_effect must be in [0, 1]")

    rng = random.Random(seed)
    rows = []
    for arm_name, completion_probability in (
        ("A_baseline", base_rate),
        ("B_checklist", base_rate + checklist_effect),
    ):
        for subject_id in range(1, arm_size + 1):
            completed = bernoulli(rng, completion_probability)
            quality = 5.0 + (1.8 * completed) + rng.gauss(0.0, 1.0)
            quality = round(max(1.0, min(7.0, quality)), 3)
            rows.append({
                "subject_id": subject_id,
                "arm": arm_name,
                "task_completed": completed,
                "quality_7pt": quality,
            })

    baseline = [r for r in rows if r["arm"] == "A_baseline"]
    checklist = [r for r in rows if r["arm"] == "B_checklist"]
    baseline_completion = mean(r["task_completed"] for r in baseline)
    checklist_completion = mean(r["task_completed"] for r in checklist)
    diff = checklist_completion - baseline_completion

    pooled = (sum(r["task_completed"] for r in baseline)
              + sum(r["task_completed"] for r in checklist)) / (2 * arm_size)
    pooled_se = math.sqrt(pooled * (1.0 - pooled) * (2.0 / arm_size))
    z = diff / pooled_se if pooled_se else 0.0
    p_value = math.erfc(abs(z) / math.sqrt(2.0))
    verdict = "PASS" if diff > 0.05 and p_value < alpha else "FAIL"

    return {
        "seed": seed,
        "arm_size": arm_size,
        "alpha": alpha,
        "minimum_effect_percentage_points": 5.0,
        "baseline": {
            "completion_rate": round(baseline_completion, 6),
            "mean_quality_7pt": round(mean(r["quality_7pt"] for r in baseline), 6),
        },
        "checklist": {
            "completion_rate": round(checklist_completion, 6),
            "mean_quality_7pt": round(mean(r["quality_7pt"] for r in checklist), 6),
        },
        "difference_percentage_points": round(diff * 100.0, 6),
        "z_score": round(z, 6),
        "p_value": p_value,
        "verdict": verdict,
        "rows": rows,
    }


def write_outputs(result: dict, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "t252_results.csv"
    summary_path = output_dir / "t252_summary.json"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["subject_id", "arm", "task_completed", "quality_7pt"]
        )
        writer.writeheader()
        writer.writerows(result["rows"])

    payload = {k: v for k, v in result.items() if k != "rows"}
    payload["csv_sha256"] = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    summary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    payload["csv_path"] = str(csv_path)
    payload["summary_path"] = str(summary_path)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--arm-size", type=int, default=DEFAULT_ARM_SIZE)
    parser.add_argument("--base-rate", type=float, default=0.62)
    parser.add_argument("--checklist-effect", type=float, default=0.08)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path("team") / "experiments" / "t252",
    )
    args = parser.parse_args()
    result = run_experiment(
        args.seed, args.arm_size, args.base_rate,
        args.checklist_effect, args.alpha,
    )
    payload = write_outputs(result, args.output_dir)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
