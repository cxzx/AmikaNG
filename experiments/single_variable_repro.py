"""T480/T565 单变量复现结果校验器（纯标准库）。

只验证已落盘观测，不代替实验执行；不足配对数、混入控制变量或缺指标时一律打回。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

FAILURE_CATEGORIES = (
    "uncontrolled_variable",
    "baseline_treatment_not_distinct",
    "missing_seed_pair",
    "insufficient_paired_samples",
    "metric_missing_or_non_finite",
    "threshold_not_met",
)


def _finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _non_iv_config(run: dict[str, Any], independent_variable: str) -> dict[str, Any]:
    config = run.get("config")
    if not isinstance(config, dict):
        return {}
    return {
        key: value
        for key, value in config.items()
        if key != independent_variable
    }


def evaluate_plan(plan: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """按计划核验配对观测，返回状态、失败类别和平均改善量。"""
    independent_variable = plan["independent_variable"]
    baseline = plan["baseline"]
    treatment = plan["treatment"]
    metric = plan["metric"]
    direction = plan.get("direction", "decrease")
    threshold = float(plan["threshold"])
    min_paired = int(plan["min_paired_samples"])

    categories: set[str] = set()
    baseline_runs: dict[Any, dict[str, Any]] = {}
    treatment_runs: dict[Any, dict[str, Any]] = {}

    for run in runs:
        config = run.get("config")
        if not isinstance(config, dict):
            categories.add("uncontrolled_variable")
            continue
        if "seed" not in run:
            categories.add("missing_seed_pair")
            continue
        value = config.get(independent_variable)
        if value == baseline:
            baseline_runs[run["seed"]] = run
        elif value == treatment:
            treatment_runs[run["seed"]] = run

    if baseline == treatment:
        categories.add("baseline_treatment_not_distinct")

    baseline_seeds = set(baseline_runs)
    treatment_seeds = set(treatment_runs)
    if baseline_seeds != treatment_seeds:
        categories.add("missing_seed_pair")

    paired_seeds = sorted(baseline_seeds & treatment_seeds, key=lambda s: str(s))
    improvements: list[float] = []
    reference_non_iv: dict[str, Any] | None = None

    for seed in paired_seeds:
        base_run = baseline_runs[seed]
        treat_run = treatment_runs[seed]
        base_config = base_run.get("config")
        treat_config = treat_run.get("config")

        if not isinstance(base_config, dict) or not isinstance(treat_config, dict):
            categories.add("uncontrolled_variable")
        else:
            if base_config.get(independent_variable) == treat_config.get(independent_variable):
                categories.add("baseline_treatment_not_distinct")
            base_non_iv = _non_iv_config(base_run, independent_variable)
            treat_non_iv = _non_iv_config(treat_run, independent_variable)
            if base_non_iv != treat_non_iv:
                categories.add("uncontrolled_variable")
            for non_iv in (base_non_iv, treat_non_iv):
                if reference_non_iv is None:
                    reference_non_iv = non_iv
                elif non_iv != reference_non_iv:
                    categories.add("uncontrolled_variable")

        base_metric = base_run.get("metrics", {}).get(metric)
        treat_metric = treat_run.get("metrics", {}).get(metric)
        if not _finite_number(base_metric) or not _finite_number(treat_metric):
            categories.add("metric_missing_or_non_finite")
            continue

        if direction == "decrease":
            improvement = float(base_metric) - float(treat_metric)
        else:
            improvement = float(treat_metric) - float(base_metric)
        improvements.append(improvement)

    sufficient = len(paired_seeds) >= min_paired and len(improvements) >= min_paired
    if len(paired_seeds) < min_paired:
        categories.add("insufficient_paired_samples")

    if sufficient:
        mean_improvement = sum(improvements) / len(improvements)
    else:
        mean_improvement = 0.0

    if mean_improvement < threshold or "metric_missing_or_non_finite" in categories:
        categories.add("threshold_not_met")

    ordered_categories = [
        category for category in FAILURE_CATEGORIES if category in categories
    ]
    return {
        "status": "reject" if ordered_categories else "pass",
        "failure_categories": ordered_categories,
        "mean_improvement": mean_improvement,
        "paired_samples": len(paired_seeds),
        "valid_metric_pairs": len(improvements),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="校验单变量配对复现结果")
    parser.add_argument("case", type=Path, help="含 plan 与 runs 的 JSON 文件")
    args = parser.parse_args()
    case = json.loads(args.case.read_text(encoding="utf-8"))
    result = evaluate_plan(case["plan"], case["runs"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
