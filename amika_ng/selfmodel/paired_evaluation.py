"""配对种子 / 多口径 / 对照组的评估汇总工具（clean-room 自研，纯标准库）。

方法来源（只借鉴公开评测思想，不复制第三方源码或数据）：
  https://www.brainintelli.com/research.html

核心约定：
- 同一随机种子下必须同时存在 treatment 与 control 记录，才构成一对；
- 差异定义为 treatment - control；
- 同时报告按决策数、时间、预算等 accounting_unit 拆分的口径；
- 用确定性 bootstrap 区间与符号检验给出诚实结论：
  supported / negative / inconclusive / insufficient_data；
- 预算不一致会被单独标出，不能把“花了更多算力”当成能力提升。

输入行格式（dict）：
  {"seed": 0, "arm": "intact", "metric": "cells_revealed",
   "accounting_unit": "decisions", "value": 3.0, "budget": 6}
"""
from __future__ import annotations

import math
import random
from statistics import fmean, median
from typing import Any, Iterable, Mapping, Optional, Sequence

REQUIRED_ROW_KEYS = ("seed", "arm", "metric", "accounting_unit", "value")
VALID_VERDICTS = ("supported", "negative", "inconclusive", "insufficient_data")


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _seed_sort_key(seed: Any) -> tuple[int, str, float]:
    if isinstance(seed, (int, float)) and not isinstance(seed, bool):
        return (0, "", float(seed))
    return (1, str(seed), 0.0)


def _validate_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"rows[{idx}] 必须是 dict")
        for key in REQUIRED_ROW_KEYS:
            if key not in row:
                raise ValueError(f"rows[{idx}] 缺少字段: {key}")
        seed = row["seed"]
        if isinstance(seed, (list, dict, bool)) or seed is None:
            raise ValueError(f"rows[{idx}].seed 必须是标量")
        for key in ("arm", "metric", "accounting_unit"):
            value = row[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"rows[{idx}].{key} 必须是非空字符串")
        if not _is_finite_number(row["value"]):
            raise ValueError(f"rows[{idx}].value 必须是有限数值")
        budget = row.get("budget")
        if budget is not None and not _is_finite_number(budget):
            raise ValueError(f"rows[{idx}].budget 必须是有限数值或 None")
        out.append(dict(row))
    return out


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("空序列不能求分位数")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = q * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def _bootstrap_mean_ci(
    diffs: Sequence[float], *, confidence: float, n_bootstrap: int, seed: int
) -> tuple[float, float]:
    if not diffs:
        raise ValueError("diffs 不能为空")
    if n_bootstrap <= 0:
        raise ValueError("n_bootstrap 必须为正整数")
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence 必须在 (0, 1) 内")
    rng = random.Random(int(seed))
    n = len(diffs)
    means = []
    for _ in range(n_bootstrap):
        sample = [diffs[rng.randrange(n)] for _ in range(n)]
        means.append(fmean(sample))
    means.sort()
    alpha = 1.0 - confidence
    return (
        _quantile(means, alpha / 2.0),
        _quantile(means, 1.0 - alpha / 2.0),
    )


def _sign_test_p(wins: int, losses: int) -> float:
    n_eff = wins + losses
    if n_eff == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n_eff, i) for i in range(k + 1)) / float(2 ** n_eff)
    return min(1.0, 2.0 * tail)


def paired_contrast(
    rows: Iterable[Mapping[str, Any]],
    *,
    treatment: str = "intact",
    control: str = "all_zero",
    metric: str = "score",
    accounting_unit: str = "decisions",
    confidence: float = 0.95,
    n_bootstrap: int = 1000,
    seed: int = 0,
    min_pairs: int = 2,
    budget_tolerance: float = 1e-9,
) -> dict[str, Any]:
    """对 treatment 与 control 做配对种子对比并返回结构化结论。"""
    if treatment == control:
        raise ValueError("treatment 与 control 不能相同")
    if not _is_finite_number(budget_tolerance) or float(budget_tolerance) < 0.0:
        raise ValueError("budget_tolerance 必须是非负有限数")
    if not isinstance(min_pairs, int) or isinstance(min_pairs, bool) or min_pairs < 1:
        raise ValueError("min_pairs 必须是正整数")

    validated = _validate_rows(rows)
    selected = [
        r for r in validated
        if r["metric"] == metric and r["accounting_unit"] == accounting_unit
    ]

    by_arm: dict[str, dict[Any, dict[str, Any]]] = {treatment: {}, control: {}}
    duplicates: list[str] = []
    for row in selected:
        arm = row["arm"]
        if arm not in by_arm:
            continue
        seed_key = row["seed"]
        if seed_key in by_arm[arm]:
            duplicates.append(f"duplicate_seed_row:{arm}:{seed_key}")
            continue
        by_arm[arm][seed_key] = row
    if duplicates:
        raise ValueError("; ".join(duplicates))

    treatment_seeds = set(by_arm[treatment])
    control_seeds = set(by_arm[control])
    complete_seeds = sorted(treatment_seeds & control_seeds, key=_seed_sort_key)
    incomplete = sorted(
        (treatment_seeds ^ control_seeds), key=_seed_sort_key
    )
    incomplete_detail = []
    for seed_key in incomplete:
        missing = []
        if seed_key not in treatment_seeds:
            missing.append(treatment)
        if seed_key not in control_seeds:
            missing.append(control)
        incomplete_detail.append({"seed": seed_key, "missing_arms": missing})

    diffs: list[float] = []
    wins = ties = losses = 0
    budget_checked = 0
    budget_missing = 0
    budget_mismatches = 0
    for seed_key in complete_seeds:
        t_val = float(by_arm[treatment][seed_key]["value"])
        c_val = float(by_arm[control][seed_key]["value"])
        diff = t_val - c_val
        diffs.append(diff)
        if diff > budget_tolerance:
            wins += 1
        elif diff < -budget_tolerance:
            losses += 1
        else:
            ties += 1

        t_budget = by_arm[treatment][seed_key].get("budget")
        c_budget = by_arm[control][seed_key].get("budget")
        if t_budget is not None and c_budget is not None:
            budget_checked += 1
            if abs(float(t_budget) - float(c_budget)) > float(budget_tolerance):
                budget_mismatches += 1
        elif t_budget is not None or c_budget is not None:
            budget_missing += 1

    n_pairs = len(diffs)
    budget_matched: Optional[bool]
    if budget_checked == 0:
        budget_matched = None
    else:
        budget_matched = budget_mismatches == 0

    if n_pairs < min_pairs:
        return {
            "treatment": treatment,
            "control": control,
            "metric": metric,
            "accounting_unit": accounting_unit,
            "n_pairs": n_pairs,
            "seeds": complete_seeds,
            "incomplete_seeds": incomplete_detail,
            "mean_diff": None,
            "median_diff": None,
            "ci_low": None,
            "ci_high": None,
            "wins": wins,
            "ties": ties,
            "losses": losses,
            "sign_test_p": None,
            "verdict": "insufficient_data",
            "confidence": float(confidence),
            "n_bootstrap": int(n_bootstrap),
            "bootstrap_seed": int(seed),
            "budget_checked": budget_checked,
            "budget_missing": budget_missing,
            "budget_mismatches": budget_mismatches,
            "budget_matched": budget_matched,
        }

    mean_diff = fmean(diffs)
    median_diff = median(diffs)
    ci_low, ci_high = _bootstrap_mean_ci(
        diffs, confidence=confidence, n_bootstrap=n_bootstrap, seed=seed
    )
    if ci_low > 0.0:
        verdict = "supported"
    elif ci_high < 0.0:
        verdict = "negative"
    else:
        verdict = "inconclusive"

    return {
        "treatment": treatment,
        "control": control,
        "metric": metric,
        "accounting_unit": accounting_unit,
        "n_pairs": n_pairs,
        "seeds": complete_seeds,
        "incomplete_seeds": incomplete_detail,
        "mean_diff": float(mean_diff),
        "median_diff": float(median_diff),
        "ci_low": float(ci_low),
        "ci_high": float(ci_high),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "sign_test_p": float(_sign_test_p(wins, losses)),
        "verdict": verdict,
        "confidence": float(confidence),
        "n_bootstrap": int(n_bootstrap),
        "bootstrap_seed": int(seed),
        "budget_checked": budget_checked,
        "budget_missing": budget_missing,
        "budget_mismatches": budget_mismatches,
        "budget_matched": budget_matched,
    }


def validate_paired_design(
    rows: Iterable[Mapping[str, Any]],
    *,
    treatment: str = "intact",
    controls: Sequence[str] = ("all_zero", "shuffled"),
    metric: str = "score",
    accounting_unit: str = "decisions",
) -> dict[str, Any]:
    """检查每个种子是否同时具备 treatment 与全部 controls。"""
    validated = _validate_rows(rows)
    selected = [
        r for r in validated
        if r["metric"] == metric and r["accounting_unit"] == accounting_unit
    ]
    arms = (treatment, *tuple(controls))
    seeds_by_arm: dict[str, set[Any]] = {arm: set() for arm in arms}
    duplicates: list[str] = []
    for row in selected:
        arm = row["arm"]
        if arm not in seeds_by_arm:
            continue
        seed_key = row["seed"]
        if seed_key in seeds_by_arm[arm]:
            duplicates.append(f"duplicate_seed_row:{arm}:{seed_key}")
        seeds_by_arm[arm].add(seed_key)

    issues: list[str] = list(duplicates)
    if not seeds_by_arm[treatment]:
        issues.append(f"missing_treatment_arm:{treatment}")
    for control in controls:
        if not seeds_by_arm[control]:
            issues.append(f"missing_control_arm:{control}")
    all_seeds = set().union(*seeds_by_arm.values()) if seeds_by_arm else set()
    incomplete: dict[str, list[Any]] = {}
    for seed_key in sorted(all_seeds, key=_seed_sort_key):
        missing = [arm for arm in arms if seed_key not in seeds_by_arm[arm]]
        if missing:
            incomplete[str(seed_key)] = missing
    if incomplete:
        issues.append(f"incomplete_pairs:{len(incomplete)}")
    return {
        "ok": not issues,
        "treatment": treatment,
        "controls": list(controls),
        "metric": metric,
        "accounting_unit": accounting_unit,
        "seeds_by_arm": {
            arm: sorted(values, key=_seed_sort_key)
            for arm, values in seeds_by_arm.items()
        },
        "incomplete_seeds": incomplete,
        "issues": issues,
    }


def multi_accounting_report(
    rows: Iterable[Mapping[str, Any]],
    *,
    treatment: str = "intact",
    controls: Sequence[str] = ("all_zero", "shuffled"),
    metrics: Sequence[str] = ("score",),
    accounting_units: Sequence[str] = ("decisions", "time"),
    confidence: float = 0.95,
    n_bootstrap: int = 1000,
    seed: int = 0,
    min_pairs: int = 2,
    budget_tolerance: float = 1e-9,
) -> dict[str, Any]:
    """按控制组、指标与核算口径批量生成配对对比，并列出设计缺口。"""
    row_list = _validate_rows(rows)
    contrasts: list[dict[str, Any]] = []
    issues: list[str] = []
    for accounting_unit in accounting_units:
        for metric in metrics:
            design = validate_paired_design(
                row_list,
                treatment=treatment,
                controls=controls,
                metric=metric,
                accounting_unit=accounting_unit,
            )
            for issue in design["issues"]:
                issues.append(f"{metric}/{accounting_unit}:{issue}")
            for control in controls:
                result = paired_contrast(
                    row_list,
                    treatment=treatment,
                    control=control,
                    metric=metric,
                    accounting_unit=accounting_unit,
                    confidence=confidence,
                    n_bootstrap=n_bootstrap,
                    seed=seed,
                    min_pairs=min_pairs,
                    budget_tolerance=budget_tolerance,
                )
                label = f"{metric}/{accounting_unit}:{treatment}-{control}"
                for item in result["incomplete_seeds"]:
                    issues.append(
                        f"{label}:incomplete_seed:{item['seed']}:missing={','.join(item['missing_arms'])}"
                    )
                if result["budget_matched"] is False:
                    issues.append(
                        f"{label}:budget_mismatch:{result['budget_mismatches']}"
                    )
                contrasts.append(result)

    verdict_counts: dict[str, int] = {key: 0 for key in VALID_VERDICTS}
    for item in contrasts:
        verdict_counts[item["verdict"]] += 1
    return {
        "kind": "paired_multi_accounting_report",
        "treatment": treatment,
        "controls": list(controls),
        "metrics": list(metrics),
        "accounting_units": list(accounting_units),
        "contrasts": contrasts,
        "verdict_counts": verdict_counts,
        "issues": issues,
        "ok": not issues,
    }
