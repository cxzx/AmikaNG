"""80M 自研 LIF 脉冲训练报告审计（clean-room 自研，纯标准库）。

思想来源（只借鉴公开评测/训练审计概念，不复制第三方源码或数据）：
  https://arxiv.org/abs/2511.08708  （阈值稳健代理梯度 / 训练稳定性）
  https://arxiv.org/abs/2603.16148  （脉冲语言模型放电率失衡诊断）
  https://www.kaggle.com/datasets/ahsanneural/neuromorphic-computing-logs

审计边界：
- 只检查训练报告是否“诚实且自洽”，不重新评测模型，也不产生权重；
- gate_pass 必须与 val_token_acc / mean_firing_rate / gate_acc_threshold 一致；
- 即使 gate_pass=true，本审计也绝不授权替换线上模型（online_replacement_allowed 恒为 False）；
- 对丢失 val_loss 的评估明细只做提示，不把训练内快速验证与独立全验证的差异当造假。

本模块不修改任何训练流程；用于交付前/汇报前自检，避免把未达标检查点写成已通过门禁。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

_REQUIRED_KEYS = (
    "kind", "params", "start_step", "steps_total_target",
    "gate_acc_threshold", "gate_pass", "val",
)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _iter_eval_entries(eval_compare: Any) -> list[dict]:
    """兼容 list / {checkpoints: [...]} / {step: {...}} 三种评估明细格式。"""
    if eval_compare is None:
        return []
    if isinstance(eval_compare, list):
        return [e for e in eval_compare if isinstance(e, dict)]
    if isinstance(eval_compare, dict):
        for key in ("checkpoints", "entries", "results", "evals"):
            seq = eval_compare.get(key)
            if isinstance(seq, list):
                return [e for e in seq if isinstance(e, dict)]
            if isinstance(seq, dict):
                return [v for v in seq.values() if isinstance(v, dict)]
        return [v for v in eval_compare.values() if isinstance(v, dict)]
    return []


def audit_spiking_training_report(
    report: Any,
    eval_compare: Any = None,
    train_log: Optional[list] = None,
) -> dict:
    """审计 80M LIF 训练报告；返回结构化结论，不修改输入。"""
    if not isinstance(report, dict):
        raise ValueError("report 必须是 dict")

    issues: list[str] = []
    warnings: list[str] = []
    for key in _REQUIRED_KEYS:
        if key not in report:
            issues.append(f"missing_key:{key}")

    val = report.get("val") if isinstance(report.get("val"), dict) else {}
    val_loss = val.get("val_loss")
    acc = val.get("val_token_acc")
    firing = val.get("mean_firing_rate")
    threshold = report.get("gate_acc_threshold", 0.8)
    claimed_pass = bool(report.get("gate_pass", False))

    params = report.get("params")
    if not (isinstance(params, int) and not isinstance(params, bool) and params > 0):
        issues.append("invalid_params")

    for name, value in (("val_loss", val_loss), ("val_token_acc", acc), ("mean_firing_rate", firing)):
        if not _is_finite_number(value):
            issues.append(f"non_finite:{name}")
    if _is_finite_number(val_loss) and float(val_loss) < 0.0:
        issues.append("negative_val_loss")
    if _is_finite_number(acc) and not (0.0 <= float(acc) <= 1.0):
        issues.append("val_token_acc_out_of_range")
    if _is_finite_number(firing):
        f = float(firing)
        if not (0.0 < f <= 1.0):
            issues.append("mean_firing_rate_out_of_range")
        elif f > 0.6:
            warnings.append("firing_rate_saturated: mean_firing_rate>0.6")
        elif f < 0.05:
            warnings.append("firing_rate_near_dead: mean_firing_rate<0.05")

    if not _is_finite_number(threshold) or not (0.0 < float(threshold) <= 1.0):
        issues.append("invalid_gate_acc_threshold")
        threshold_f: Optional[float] = None
    else:
        threshold_f = float(threshold)

    metrics_finite = all(
        _is_finite_number(v) for v in (val_loss, acc, firing)
    )
    expected_gate = bool(
        metrics_finite
        and threshold_f is not None
        and float(acc) >= threshold_f
        and float(firing) > 0.0
    )
    gate_consistent = bool(metrics_finite and claimed_pass == expected_gate)
    if claimed_pass and not expected_gate and metrics_finite:
        issues.append("gate_pass_inconsistent: gate_pass=true 但指标未达到阈值/无放电")
    if (not claimed_pass) and expected_gate:
        warnings.append("gate_pass_conservative: 指标达到阈值但 gate_pass=false")

    eval_entries = _iter_eval_entries(eval_compare)
    eval_valid = [
        e for e in eval_entries
        if _is_finite_number(e.get("val_loss"))
        and _is_finite_number(e.get("val_token_acc"))
    ]
    best_eval = None
    if eval_valid:
        best = min(eval_valid, key=lambda e: float(e["val_loss"]))
        best_eval = {
            "step": best.get("step"),
            "val_loss": float(best["val_loss"]),
            "val_token_acc": float(best["val_token_acc"]),
        }
        report_best = report.get("best_val_loss")
        if _is_finite_number(report_best) and abs(float(report_best) - best_eval["val_loss"]) > 1e-3:
            warnings.append(
                "best_val_loss_mismatch: report.best_val_loss=%.6f vs eval_compare min=%.6f"
                % (float(report_best), best_eval["val_loss"])
            )
        if best_eval["val_token_acc"] >= (threshold_f or 1.0) and not claimed_pass:
            warnings.append("eval_compare_shows_pass_but_report_gate_false")
    elif eval_compare is not None:
        warnings.append("eval_compare_unrecognized_or_empty")

    log_rows = [r for r in (train_log or []) if isinstance(r, dict)]
    if log_rows:
        bad_loss = sum(
            1 for r in log_rows
            if "loss" in r and not _is_finite_number(r.get("loss"))
        )
        skipped = sum(
            1 for r in log_rows
            if r.get("step_applied") is False or bool(r.get("grad_skipped"))
        )
        if bad_loss:
            warnings.append(f"train_log_non_finite_loss_rows:{bad_loss}")
        if skipped:
            warnings.append(f"train_log_skipped_step_rows:{skipped}")

    if issues:
        status = "invalid_report"
    elif claimed_pass and expected_gate:
        status = "gate_passed_needs_review"
    else:
        status = "gate_blocked"

    return {
        "ok": len(issues) == 0,
        "status": status,
        "gate_pass": claimed_pass,
        "gate_pass_consistent": gate_consistent,
        "expected_gate_by_metrics": expected_gate,
        "online_replacement_allowed": False,
        "promotion_policy": (
            "本审计只核对报告自洽性；即使 gate_pass=true 也需独立全验证集评测、"
            "泄露审计与显式发布评审，绝不自动替换线上模型。"
        ),
        "issues": issues,
        "warnings": warnings,
        "summary": {
            "params": params,
            "start_step": report.get("start_step"),
            "steps_total_target": report.get("steps_total_target"),
            "val_loss": val_loss,
            "val_token_acc": acc,
            "mean_firing_rate": firing,
            "gate_acc_threshold": threshold,
            "best_val_loss": report.get("best_val_loss"),
            "best_eval": best_eval,
        },
    }


def audit_spiking_training_paths(
    report_path: str | Path,
    eval_compare_path: Optional[str | Path] = None,
    train_log_path: Optional[str | Path] = None,
) -> dict:
    """从本地文件读取报告并审计；文件缺失或 JSON 损坏时抛异常而不是猜结果。"""
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    eval_compare = None
    if eval_compare_path is not None and Path(eval_compare_path).exists():
        eval_compare = json.loads(Path(eval_compare_path).read_text(encoding="utf-8"))
    train_log = None
    if train_log_path is not None and Path(train_log_path).exists():
        rows = []
        for line in Path(train_log_path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                rows.append({"loss": "corrupt_json_line"})
        train_log = rows
    return audit_spiking_training_report(report, eval_compare=eval_compare, train_log=train_log)


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="审计 80M LIF 训练报告自洽性与门禁口径")
    ap.add_argument("report")
    ap.add_argument("--eval-compare", default="")
    ap.add_argument("--train-log", default="")
    args = ap.parse_args()
    result = audit_spiking_training_paths(
        args.report,
        eval_compare_path=args.eval_compare or None,
        train_log_path=args.train_log or None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
