"""持续学习锚点与学习效率审计（clean-room 自研，纯标准库 + NumPy）。

思想来源（只登记公开思想与链接，未复制任何第三方源码/数据/权重）：
1. Kaggle Discussion #770770 "Never Forget: a 135M model learns 10 lessons in its
   weights without losing old knowledge"
   https://www.kaggle.com/discussions/general/770770
   公开要点：把模型复制一份作为“第一天锚点（day-one anchor）”并冻结，后续每个
   新 lesson 都同时对照该锚点与上一轮，而不是只看紧邻的上一轮；旧知识保持需要
   单独评测，不能只报新任务分数。
2. Kaggle Discussion #775594 "Fast Learner: how many lessons a small brain needs
   to pass a hidden exam"
   https://www.kaggle.com/discussions/general/775594
   公开要点：样本效率应以“第一次达到隐藏评测阈值的 lesson/样本数”衡量，并同时
   记录 best score；只看最终分数会把「更晚才达标」和「更早达标但后期停滞」混在
   一起。

本模块只提供给定评测向量的纯统计口径：
- 不读取模型权重，不训练模型，不自动写入成长账本或替换线上权重；
- 没有真实评测数据时返回明确字段，不伪造能力提升或负迁移结论。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

import numpy as np


def _finite_vector(values: Any, name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} 需为一维数值序列")
    if arr.size == 0:
        raise ValueError(f"{name} 不能为空")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} 包含 NaN/Inf")
    return arr


def lessons_to_threshold(lessons: Any, scores: Any, threshold: float) -> dict[str, Any]:
    """统计首次达到隐藏评测阈值的 lesson 数与最佳分数。

    ``lessons`` 是递增的训练量（样本数/步数/lesson 数），``scores`` 是对应
    隐藏评测分数（越高越好）。未达到阈值时 ``passed=False`` 且
    ``first_pass_lesson=None``，不拿最后一个分数冒充达标。
    """
    x = _finite_vector(lessons, "lessons")
    y = _finite_vector(scores, "scores")
    if x.size != y.size:
        raise ValueError("lessons 与 scores 长度需一致")
    if np.any(np.diff(x) < 0):
        raise ValueError("lessons 需按非递减顺序给出")
    thr = float(threshold)
    if not np.isfinite(thr):
        raise ValueError("threshold 需为有限数值")

    hits = np.flatnonzero(y >= thr)
    passed = bool(hits.size > 0)
    first_idx = int(hits[0]) if passed else None
    best_idx = int(np.argmax(y))
    return {
        "passed": passed,
        "threshold": thr,
        "first_pass_index": first_idx,
        "first_pass_lesson": float(x[first_idx]) if passed else None,
        "best_score": float(y[best_idx]),
        "best_lesson": float(x[best_idx]),
        "evaluations": int(x.size),
        "note": "first_pass_lesson 只表示在给定评测序列中首次达到阈值；不证明泛化到未见任务。",
    }


def anchor_report(
    day_one_scores: Any,
    previous_scores: Any,
    current_scores: Any,
    *,
    task_names: Optional[Iterable[Any]] = None,
    tolerance: float = 0.05,
) -> dict[str, Any]:
    """对比“第一天锚点 / 上一轮锚点 / 当前模型”在旧任务上的保持情况。

    三个输入是同一组旧任务的评测分数（越高越好）。返回均值、相对两个锚点的
    差值、逐任务回归列表与最差下降；任一任务下降超过 ``tolerance`` 即视为该
    锚点下发生回归。该统计不替代任务级原始明细，也不把“未回归”写成能力提升。
    """
    day = _finite_vector(day_one_scores, "day_one_scores")
    prev = _finite_vector(previous_scores, "previous_scores")
    cur = _finite_vector(current_scores, "current_scores")
    if not (day.size == prev.size == cur.size):
        raise ValueError("day_one_scores / previous_scores / current_scores 长度需一致")
    tol = float(tolerance)
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("tolerance 需为不小于 0 的有限数值")

    n = int(cur.size)
    if task_names is None:
        names = [f"task_{i}" for i in range(n)]
    else:
        if isinstance(task_names, (str, bytes)):
            raise ValueError("task_names 需为任务名序列")
        names = list(task_names)
        if len(names) != n:
            raise ValueError("task_names 长度需与任务分数一致")
        if len(set(map(str, names))) != n:
            raise ValueError("task_names 不能包含重复名称")

    delta_day = cur - day
    delta_prev = cur - prev
    reg_day = [names[i] for i in range(n) if delta_day[i] < -tol]
    reg_prev = [names[i] for i in range(n) if delta_prev[i] < -tol]
    worst_idx = int(np.argmin(delta_day))
    per_task = [
        {
            "task": names[i],
            "day_one": float(day[i]),
            "previous": float(prev[i]),
            "current": float(cur[i]),
            "delta_vs_day_one": float(delta_day[i]),
            "delta_vs_previous": float(delta_prev[i]),
            "regressed_vs_day_one": bool(delta_day[i] < -tol),
            "regressed_vs_previous": bool(delta_prev[i] < -tol),
        }
        for i in range(n)
    ]
    mean_day = float(np.mean(day))
    mean_prev = float(np.mean(prev))
    mean_cur = float(np.mean(cur))
    mean_delta_day = float(np.mean(delta_day))
    mean_delta_prev = float(np.mean(delta_prev))
    if reg_day or mean_delta_day < -tol:
        verdict = "day_one_regression"
    elif mean_delta_day > tol:
        verdict = "improved_vs_day_one"
    else:
        verdict = "stable_within_tol"
    return {
        "status": "ok",
        "n_tasks": n,
        "tolerance": tol,
        "mean_day_one": mean_day,
        "mean_previous": mean_prev,
        "mean_current": mean_cur,
        "delta_vs_day_one": mean_delta_day,
        "delta_vs_previous": mean_delta_prev,
        "regressed_vs_day_one": reg_day,
        "regressed_vs_previous": reg_prev,
        "worst_drop_vs_day_one": {
            "task": names[worst_idx],
            "delta": float(delta_day[worst_idx]),
        },
        "verdict": verdict,
        "per_task": per_task,
        "note": "只描述给定旧任务评测；不证明新任务学会，也不代表可以替换线上权重。",
    }
