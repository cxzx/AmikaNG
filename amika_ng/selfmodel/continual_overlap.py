"""持续学习类别重叠评测（clean-room 自研，纯标准库 + NumPy）。

思想来源（只登记思想与公开链接，未复制任何第三方源码）：
CLOVER: Class-Overlap in Continual Learning（Kaggle 公开 notebook）
https://www.kaggle.com/code/danushkumarv/clover-class-overlap-in-continual-learning

公开内容的核心提示：
- 多数持续学习基准默认任务之间类别不重叠（disjoint），但真实数据流常会重新出现
  已经见过的类别（revisit / class overlap）；
- 因此除了 ACC / BWT 等总分，还应区分 disjoint、partial overlap、exact replay
  三种数据流，并分别统计“首次出现的 fresh 类”和“此前已出现的 revisited 类”的
  准确率，检查重新暴露是在恢复旧知识，还是再次覆盖旧知识。

本模块只做给定评测结果的统计口径，不声称任何模型已经达到持续学习能力，也不
自动把报告写入成长账本或替换线上模型。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

import numpy as np


def _normalize_tasks(task_classes: Any) -> list[list[Any]]:
    """校验任务-类别清单并返回每任务去重后的列表（保持首次出现顺序）。"""
    if isinstance(task_classes, (str, bytes)) or not isinstance(task_classes, (list, tuple)):
        raise ValueError("task_classes 需为“每个任务的类别列表”序列")
    tasks: list[list[Any]] = []
    for i, raw in enumerate(task_classes):
        if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple, set)):
            raise ValueError(f"第 {i} 个任务的类别清单需为列表/集合")
        if len(raw) == 0:
            raise ValueError(f"第 {i} 个任务的类别清单不能为空")
        seen_in_task: set[Any] = set()
        items: list[Any] = []
        for cls in raw:
            try:
                hash(cls)
            except TypeError as exc:
                raise ValueError(f"第 {i} 个任务包含不可哈希的类别 ID: {cls!r}") from exc
            if cls in seen_in_task:
                raise ValueError(f"第 {i} 个任务包含重复类别 ID: {cls!r}")
            seen_in_task.add(cls)
            items.append(cls)
        tasks.append(items)
    if len(tasks) < 2:
        raise ValueError("至少需要 2 个任务（阶段）才能评估类别重叠")
    return tasks


def _sorted_ids(items: Iterable[Any]) -> list[Any]:
    return sorted(list(items), key=lambda x: (type(x).__name__, str(x)))


def classify_stream(task_classes: Any) -> dict[str, Any]:
    """根据每个任务包含的类别，判定数据流是 disjoint / partial_overlap / exact_replay。"""
    tasks = _normalize_tasks(task_classes)
    seen: set[Any] = set()
    repeated_memberships = 0
    repeated_classes: set[Any] = set()
    total_memberships = 0
    for task in tasks:
        for cls in task:
            total_memberships += 1
            if cls in seen:
                repeated_memberships += 1
                repeated_classes.add(cls)
            else:
                seen.add(cls)
    sets = [frozenset(t) for t in tasks]
    all_same = len(set(sets)) == 1
    if all_same:
        stream_type = "exact_replay"
    elif repeated_memberships == 0:
        stream_type = "disjoint"
    else:
        stream_type = "partial_overlap"
    return {
        "stream_type": stream_type,
        "n_tasks": len(tasks),
        "n_unique_classes": len(seen),
        "n_repeated_classes": len(repeated_classes),
        "n_repeated_memberships": repeated_memberships,
        "total_memberships": total_memberships,
        "revisit_ratio": (repeated_memberships / total_memberships) if total_memberships else 0.0,
        "task_sizes": [len(t) for t in tasks],
        "has_overlap": repeated_memberships > 0,
        "repeated_classes": _sorted_ids(repeated_classes),
        "note": "stream_type 只描述输入清单；exact_replay 要求每个任务类别集合完全相同。",
    }


def overlap_report(
    class_scores: Any,
    task_classes: Any,
    *,
    class_order: Optional[Iterable[Any]] = None,
    tolerance: float = 0.05,
) -> dict[str, Any]:
    """统计 fresh 类与 revisited 类的准确率差异。

    ``class_scores`` 形状为 (阶段数, 类别数)：行 i 是第 i 个任务训练结束后的评测，
    列 j 对应 ``class_order`` 中的类别。``task_classes`` 长度需等于阶段数，给出每个
    任务训练时包含的类别；某类别若在当前任务之前出现过，则当前轮记为 revisited，
    否则记为 fresh。

    返回按“类别出现次数”加权的总体均值、逐阶段明细与最终阶段签名。该统计不区分
    类别内部样本量差异，也不替代原始类别级评测明细；没有任何 revisit 时
    ``revisit_acc_mean`` 为 None，签名记为 not_applicable，而不是伪造 0 分。
    """
    tasks = _normalize_tasks(task_classes)
    n_tasks = len(tasks)
    tol = float(tolerance)
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("tolerance 需为不小于 0 的有限数值")

    all_classes: set[Any] = set()
    for task in tasks:
        all_classes.update(task)
    if class_order is None:
        order = _sorted_ids(all_classes)
    else:
        if isinstance(class_order, (str, bytes)):
            raise ValueError("class_order 需为类别 ID 序列")
        order = list(class_order)
        if len(order) != len(set(order)):
            raise ValueError("class_order 包含重复类别")
        if set(order) != all_classes:
            raise ValueError("class_order 的类别集合需与 task_classes 一致")

    arr = np.asarray(class_scores, dtype=np.float64)
    if arr.ndim != 2:
        raise ValueError("class_scores 需为二维矩阵（阶段 × 类别）")
    if arr.shape[0] != n_tasks:
        raise ValueError(f"class_scores 阶段数 {arr.shape[0]} 需等于任务数 {n_tasks}")
    if arr.shape[1] != len(order):
        raise ValueError(f"class_scores 类别列数 {arr.shape[1]} 需等于类别数 {len(order)}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("class_scores 包含 NaN/Inf")

    index = {cls: j for j, cls in enumerate(order)}
    seen: set[Any] = set()
    fresh_values: list[float] = []
    revisit_values: list[float] = []
    per_stage: list[dict[str, Any]] = []
    for stage, task in enumerate(tasks):
        current = set(task)
        fresh = current - seen
        revisited = current & seen
        fresh_vals = [float(arr[stage, index[cls]]) for cls in fresh]
        revisit_vals = [float(arr[stage, index[cls]]) for cls in revisited]
        fresh_acc = float(np.mean(fresh_vals)) if fresh_vals else None
        revisit_acc = float(np.mean(revisit_vals)) if revisit_vals else None
        gap = (revisit_acc - fresh_acc) if (revisit_acc is not None and fresh_acc is not None) else None
        per_stage.append({
            "stage": stage,
            "n_fresh": len(fresh_vals),
            "n_revisited": len(revisit_vals),
            "fresh_classes": _sorted_ids(fresh),
            "revisited_classes": _sorted_ids(revisited),
            "fresh_acc": fresh_acc,
            "revisit_acc": revisit_acc,
            "revisit_gap": gap,
        })
        fresh_values.extend(fresh_vals)
        revisit_values.extend(revisit_vals)
        seen |= current

    fresh_mean = float(np.mean(fresh_values)) if fresh_values else None
    revisit_mean = float(np.mean(revisit_values)) if revisit_values else None
    gap = (revisit_mean - fresh_mean) if (revisit_mean is not None and fresh_mean is not None) else None
    if gap is None:
        signature = "not_applicable"
    elif gap > tol:
        signature = "revisit_better"
    elif gap < -tol:
        signature = "fresh_better"
    else:
        signature = "neutral_within_tol"
    final = per_stage[-1]
    return {
        "status": "ok",
        "stream": classify_stream(tasks),
        "n_stages": n_tasks,
        "n_classes": len(order),
        "class_order": order,
        "fresh_acc_mean": fresh_mean,
        "revisit_acc_mean": revisit_mean,
        "revisit_gap": gap,
        "revisit_signature": signature,
        "tolerance": tol,
        "per_stage": per_stage,
        "final_stage": {
            "stage": final["stage"],
            "fresh_acc": final["fresh_acc"],
            "revisit_acc": final["revisit_acc"],
            "revisit_gap": final["revisit_gap"],
        },
        "note": "只描述给定评测矩阵；未验证模型达标或可上线，也不替代完整类别级评测明细。",
    }
