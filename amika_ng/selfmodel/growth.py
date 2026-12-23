"""东方青龙（龙女）成长闭环：课程学习、回放评测与学期账本的统一编排骨架。

clean-room 自研（纯标准库 + NumPy，无第三方 ML 依赖）。
设计目标：把「持续学习、按阶段成长、创作/推理/情感交互」从分散在
train / eval_harness / persona / maker / agent 的能力，收口为一个主核可查询的
学期状态机与门禁，供能力调度器（growth.status / growth.record / growth.plan）调用。

身份口径：产品实体只仅仅是东方青龙（龙女），不称「虚拟学生」，不做任何
第三方人物/项目的化身或复刻；这里只对齐公开的持续成长能力路线。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np

VERSION = 1
RETENTION_LIMIT = 1.15

COMPETENCY_KEYS = ("creation", "reasoning", "coding", "multimodal", "knowledge", "emotion")
TRANSFER_KEYS = ("bwt", "fwt", "forgetting")

SEMESTERS: list[dict[str, Any]] = [
    {
        "id": "year1-fall",
        "label": "大一上 · 表达与对话",
        "focus": ["creation", "conversation"],
        "milestones": {"creation": 0.45, "knowledge": 0.40},
    },
    {
        "id": "year1-spring",
        "label": "大一下 · 创作与多模态",
        "focus": ["creation", "multimodal"],
        "milestones": {"creation": 0.60, "multimodal": 0.45, "knowledge": 0.50},
    },
    {
        "id": "year2-fall",
        "label": "大二上 · 推理与学科",
        "focus": ["reasoning", "knowledge"],
        "milestones": {"reasoning": 0.50, "knowledge": 0.60},
    },
    {
        "id": "year2-spring",
        "label": "大二下 · 编程与网页",
        "focus": ["coding", "reasoning"],
        "milestones": {"coding": 0.50, "reasoning": 0.60},
    },
    {
        "id": "year3-fall",
        "label": "大三上 · 自主研究与工程",
        "focus": ["coding", "knowledge", "reasoning"],
        "milestones": {"coding": 0.65, "reasoning": 0.70, "knowledge": 0.70},
    },
    {
        "id": "year4",
        "label": "大四 · 综合成长与情感陪伴",
        "focus": ["emotion", "reasoning", "creation"],
        "milestones": {"emotion": 0.65, "reasoning": 0.75, "creation": 0.75},
    },
]

ACTIONS: dict[str, str] = {
    "creation": "用 maker / generative_pipeline 做固定题目创作评测，并把高分样例回灌训练语料。",
    "reasoning": "用 agent + deepthink 跑多步推理/数学题评测，记录样例级配对结果并补薄弱题型。",
    "coding": "用 coding_skills / agent 跑小型编程与网页任务，沙盒测试通过后才计入能力分。",
    "multimodal": "用 multimodal_core / mm_lite 做图文对齐与音频切片评测，记录 hit@1 与损失。",
    "knowledge": "用 booklib / academic 检索增强并做知识问答评测，优先补低置信度主题。",
    "emotion": "用 persona / pet_emotion / live2d 做情绪识别与表情动作映射评测，检查长程记忆一致性。",
}


def list_semesters() -> list[dict[str, Any]]:
    """返回学期阶段定义（副本，防止调用方误改常量）。"""
    return json.loads(json.dumps(SEMESTERS, ensure_ascii=False))


def continual_metrics(matrix: Any, baseline: Optional[Any] = None) -> dict[str, Any]:
    """从“训练阶段 × 任务”评测矩阵计算持续学习迁移指标（干净实现）。

    矩阵每行是一个训练阶段结束后的评测，每列是一个任务，数值越大越好。
    - bwt：最后阶段对旧任务相对“刚学完该任务”的平均变化（正=保持更好，负=遗忘）。
    - forgetting：旧任务历史最佳与最后阶段之差（越大遗忘越多）。
    - fwt：可选 baseline 时，学新任务前对下一任务的表现高出随机/未训练基线的平均幅度。
    矩阵必须为方阵且至少 2×2；只接受有限数值，避免把 NaN 写成能力。
    """
    arr = np.asarray(matrix, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < 2 or arr.shape[0] != arr.shape[1]:
        raise ValueError("evaluation_matrix 需为至少 2×2 的方阵（行=训练阶段，列=任务）")
    if not np.all(np.isfinite(arr)):
        raise ValueError("evaluation_matrix 包含 NaN/Inf")
    n = arr.shape[0]
    last = arr[-1]
    diag = np.asarray([arr[i, i] for i in range(n)], dtype=np.float64)
    bwt = float(np.mean(last[:-1] - diag[:-1]))
    best_old = np.max(arr[:, :-1], axis=0)
    forgetting = float(np.mean(best_old - last[:-1]))
    fwt = None
    if baseline is not None:
        base = np.asarray(baseline, dtype=np.float64).reshape(-1)
        if base.size < n:
            raise ValueError("baseline 长度需不少于任务数")
        if not np.all(np.isfinite(base[:n])):
            raise ValueError("baseline 包含 NaN/Inf")
        fwt = float(np.mean([arr[i - 1, i] - base[i] for i in range(1, n)]))
    return {"bwt": bwt, "fwt": fwt, "forgetting": forgetting}


def curve_to_task_matrix(curve: Any, task_names: Optional[Any] = None) -> dict[str, Any]:
    """把 eval_harness --growth 的 checkpoint 曲线转成“训练阶段 × 任务”方阵。

    曲线每项至少包含 ``step`` 以及各任务的分数/损失字段。优先使用 top1 类
    分数（越高越好）；没有 top1 时把 loss 转成单调的 ``1/(1+loss)`` 分数。
    2 个任务时取最早与最后两个 checkpoint 作为两个训练阶段；任务更多时
    等距抽取对应数量的 checkpoint。该矩阵只用于迁移指标计算，不替代原始曲线。
    """
    if not isinstance(curve, (list, tuple)) or len(curve) < 2:
        raise ValueError("growth curve 至少需要 2 个 checkpoint")
    names = list(task_names or ("eval", "retention"))
    if len(names) < 2:
        raise ValueError("task_names 至少需要 2 个任务")
    top_keys = {"eval": "top1", "retention": "retention_top1"}
    loss_keys = {"eval": "eval_loss", "retention": "retention_loss"}
    rows: list[list[float]] = []
    steps: list[int] = []
    fallback = False
    for item in curve:
        if not isinstance(item, dict):
            raise ValueError("growth curve 每项必须是字典")
        vals: list[float] = []
        for name in names:
            top_key = top_keys.get(name, f"{name}_top1")
            loss_key = loss_keys.get(name, f"{name}_loss")
            if item.get(top_key) is not None:
                v = float(item[top_key])
            elif item.get(loss_key) is not None:
                loss = float(item[loss_key])
                if not np.isfinite(loss):
                    raise ValueError(f"growth curve 的 {loss_key} 包含 NaN/Inf")
                v = 1.0 / (1.0 + max(0.0, loss))
                fallback = True
            else:
                raise ValueError(f"growth curve 缺少 {top_key}/{loss_key}")
            if not np.isfinite(v):
                raise ValueError(f"growth curve 的 {name} 指标包含 NaN/Inf")
            vals.append(v)
        rows.append(vals)
        steps.append(int(item.get("step", len(steps))))
    n = len(names)
    if n == 2:
        idxs = [0, len(rows) - 1]
    else:
        idxs = [int(round(i * (len(rows) - 1) / (n - 1))) for i in range(n)]
    matrix = [rows[i] for i in idxs]
    return {
        "matrix": matrix,
        "task_names": names,
        "stage_steps": [steps[i] for i in idxs],
        "source_metric": "loss_score_1/(1+loss)" if fallback else "top1",
        "curve_points": len(rows),
    }


def _default_dir(store_dir: Optional[str | os.PathLike] = None) -> Path:
    if store_dir:
        return Path(store_dir)
    env = os.environ.get("AMIKA_GROWTH_DIR")
    if env:
        return Path(env)
    return Path.cwd() / "data" / "growth"


def _normalize_metrics(metrics: Optional[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for key in (*COMPETENCY_KEYS, *TRANSFER_KEYS, "retention_ratio", "val_loss", "gate_loss"):
        if metrics and metrics.get(key) is not None:
            try:
                val = float(metrics[key])
            except (TypeError, ValueError):
                continue
            if not np.isfinite(val):
                continue
            if key in COMPETENCY_KEYS:
                val = max(0.0, min(1.0, val))
            out[key] = val
    return out


class GrowthLedger:
    """学期成长账本：评测 → 门禁 → 晋级 → 下一步自研训练计划。"""

    def __init__(self, store_dir: Optional[str | os.PathLike] = None):
        self.dir = _default_dir(store_dir)
        self.path = self.dir / "growth_ledger.json"
        self.state = self._load()

    def _default_state(self) -> dict[str, Any]:
        return {"version": VERSION, "semester_index": 0, "records": [], "updated_at": None}

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return self._default_state()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return self._default_state()
            data.setdefault("version", VERSION)
            data.setdefault("semester_index", 0)
            data.setdefault("records", [])
            data["semester_index"] = max(0, min(len(SEMESTERS) - 1, int(data["semester_index"])))
            return data
        except Exception:
            return self._default_state()

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state["updated_at"] = time.time()
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def current_semester(self) -> dict[str, Any]:
        idx = int(self.state.get("semester_index") or 0)
        return SEMESTERS[max(0, min(len(SEMESTERS) - 1, idx))]

    def evaluate(self, metrics: Optional[dict[str, Any]]) -> dict[str, Any]:
        norm = _normalize_metrics(metrics)
        stage = self.current_semester()
        missing = []
        for key, target in (stage.get("milestones") or {}).items():
            if float(norm.get(key, 0.0)) < float(target):
                missing.append({"capability": key, "target": float(target),
                                "current": float(norm.get(key, 0.0))})
        retention_ratio = norm.get("retention_ratio")
        retention_ok = True if retention_ratio is None else retention_ratio <= RETENTION_LIMIT
        passed = (not missing) and retention_ok
        return {
            "semester": stage,
            "metrics": norm,
            "missing": missing,
            "retention_ratio": retention_ratio,
            "retention_ok": retention_ok,
            "transfer": {k: norm.get(k) for k in TRANSFER_KEYS if k in norm},
            "passed": passed,
        }

    def record(self, metrics: Optional[dict[str, Any]], notes: str = "",
               *, evaluation_matrix: Optional[Any] = None,
               task_names: Optional[Any] = None,
               stage_steps: Optional[Any] = None) -> dict[str, Any]:
        ev = self.evaluate(metrics)
        idx = int(self.state.get("semester_index") or 0)
        rec = {
            "ts": time.time(),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "semester_id": ev["semester"]["id"],
            "metrics": ev["metrics"],
            "missing": ev["missing"],
            "retention_ratio": ev["retention_ratio"],
            "retention_ok": ev["retention_ok"],
            "bwt": ev["metrics"].get("bwt"),
            "fwt": ev["metrics"].get("fwt"),
            "forgetting": ev["metrics"].get("forgetting"),
            "passed": ev["passed"],
            "notes": str(notes or ""),
        }
        if evaluation_matrix is not None:
            rec["evaluation_matrix"] = evaluation_matrix
            if task_names is not None:
                rec["task_names"] = list(task_names)
            if stage_steps is not None:
                rec["stage_steps"] = list(stage_steps)
        advanced_to = None
        graduated = False
        if ev["passed"]:
            if idx < len(SEMESTERS) - 1:
                idx += 1
                self.state["semester_index"] = idx
                advanced_to = SEMESTERS[idx]["id"]
            else:
                graduated = True
        self.state["records"] = (list(self.state.get("records") or []) + [rec])[-200:]
        self._save()
        return {
            "ok": True,
            "record": rec,
            "semester_index": idx,
            "current_semester": self.current_semester(),
            "advanced_to": advanced_to,
            "graduated": graduated,
        }

    def status(self) -> dict[str, Any]:
        idx = int(self.state.get("semester_index") or 0)
        stage = self.current_semester()
        records = list(self.state.get("records") or [])
        latest = records[-1] if records else None
        scores = np.asarray([float((latest or {}).get("metrics", {}).get(k, 0.0))
                             for k in COMPETENCY_KEYS], dtype=np.float64)
        return {
            "ok": True,
            "version": VERSION,
            "identity": "东方青龙（龙女）",
            "semester": stage,
            "semester_index": idx,
            "total_semesters": len(SEMESTERS),
            "graduated": bool(latest and latest.get("passed") and idx == len(SEMESTERS) - 1),
            "latest": latest,
            "gate": self.evaluate((latest or {}).get("metrics") or {}),
            "average_score": round(float(np.mean(scores)), 4) if scores.size else 0.0,
            "history": records[-10:],
            "ledger_path": str(self.path),
        }

    def plan(self) -> dict[str, Any]:
        idx = int(self.state.get("semester_index") or 0)
        stage = self.current_semester()
        records = list(self.state.get("records") or [])
        latest_metrics = (records[-1].get("metrics") if records else {}) or {}
        ev = self.evaluate(latest_metrics)
        missing_keys = [m["capability"] for m in ev["missing"]]
        if not missing_keys:
            missing_keys = list(stage.get("milestones") or {})
        actions = [ACTIONS.get(k, f"针对 {k} 增加固定评测集。") for k in missing_keys]
        return {
            "ok": True,
            "identity": "东方青龙（龙女）",
            "semester": stage,
            "semester_index": idx,
            "missing": missing_keys,
            "actions": actions,
            "curriculum_hint": {
                "stages": min(len(SEMESTERS), idx + 2),
                "replay_ratio": round(min(0.25, 0.05 * (idx + 1)), 2),
                "snapshot_steps": [100, 200, 300],
                "retention_limit": RETENTION_LIMIT,
            },
            "evaluation_hint": "用 experiments/eval_harness.py --growth 的 checkpoint 序列评成长曲线，旧知识保持红线 ≤ 1.15；有阶段×任务矩阵时用 continual_metrics 计算 BWT/FWT/forgetting 并写入账本。",
        }


def growth_status(store_dir: Optional[str | os.PathLike] = None) -> dict[str, Any]:
    """读取当前学期账本状态。"""
    return GrowthLedger(store_dir).status()


def growth_record(metrics: Optional[dict[str, Any]] = None, notes: str = "",
                  store_dir: Optional[str | os.PathLike] = None,
                  *, evaluation_matrix: Optional[Any] = None,
                  task_names: Optional[Any] = None,
                  stage_steps: Optional[Any] = None) -> dict[str, Any]:
    """记录一次成长评测并判定是否晋级下一学期。"""
    return GrowthLedger(store_dir).record(
        metrics or {}, notes=notes, evaluation_matrix=evaluation_matrix,
        task_names=task_names, stage_steps=stage_steps)


def growth_plan(store_dir: Optional[str | os.PathLike] = None) -> dict[str, Any]:
    """返回当前学期的自研训练/评测下一步计划。"""
    return GrowthLedger(store_dir).plan()


def growth_record_from_meta(meta_path: str | os.PathLike, notes: str = "",
                            store_dir: Optional[str | os.PathLike] = None) -> dict[str, Any]:
    """从训练/固定评测产物（best.meta.json 等）自动回填成长账本。

    只记录文件里真实存在的指标（能力分、val_loss、gate_loss、retention_ratio 等），
    不把损失值伪造为能力分；没有能力里程碑时正常判定为未晋级，保留可追溯记录。
    """
    p = Path(meta_path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"评测/训练 meta 文件不存在: {p}")
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"meta 文件不是 JSON 对象: {p}")
    sources = [doc]
    if isinstance(doc.get("metrics"), dict):
        sources.append(doc["metrics"])
    if isinstance(doc.get("eval"), dict):
        sources.append(doc["eval"])
    metrics: dict[str, Any] = {}
    for src in sources:
        for key in (*COMPETENCY_KEYS, *TRANSFER_KEYS, "retention_ratio", "val_loss", "gate_loss"):
            if src.get(key) is not None:
                metrics[key] = src[key]
    matrix = doc.get("evaluation_matrix") if doc.get("evaluation_matrix") is not None else doc.get("task_matrix")
    task_names = doc.get("task_names") if doc.get("task_names") is not None else doc.get("tasks")
    stage_steps = doc.get("stage_steps") if doc.get("stage_steps") is not None else doc.get("snapshot_steps")
    if matrix is not None:
        baseline = doc.get("baseline") if doc.get("baseline") is not None else doc.get("task_baseline")
        computed = continual_metrics(matrix, baseline=baseline)
        for key, val in computed.items():
            if val is not None and key not in metrics:
                metrics[key] = val
    tag_parts = [f"source={p.name}"]
    for key in ("step", "val_loss", "gate_loss"):
        if doc.get(key) is not None:
            tag_parts.append(f"{key}={doc[key]}")
    note = "; ".join(tag_parts + ([str(notes)] if notes else []))
    out = GrowthLedger(store_dir).record(
        metrics, notes=note, evaluation_matrix=matrix,
        task_names=task_names, stage_steps=stage_steps)
    out["source"] = str(p)
    if matrix is not None:
        out["evaluation_matrix"] = matrix
        out["task_names"] = list(task_names) if task_names is not None else None
    return out


def growth_record_from_curve(curve: Any, notes: str = "",
                             store_dir: Optional[str | os.PathLike] = None,
                             *, task_names: Optional[Any] = None,
                             arm: str = "") -> dict[str, Any]:
    """把 checkpoint 成长曲线转成阶段×任务矩阵并自动写入成长账本。"""
    conv = curve_to_task_matrix(curve, task_names=task_names)
    computed = continual_metrics(conv["matrix"])
    metrics: dict[str, Any] = {k: v for k, v in computed.items() if v is not None}
    tag = "growth_curve"
    if arm:
        tag += f":{arm}"
    note = f"source={tag}; stages={conv['stage_steps']}; metric={conv['source_metric']}"
    if notes:
        note += f"; {notes}"
    out = GrowthLedger(store_dir).record(
        metrics, notes=note, evaluation_matrix=conv["matrix"],
        task_names=conv["task_names"], stage_steps=conv["stage_steps"])
    out.update({"ok": bool(out.get("ok")), "curve_points": conv["curve_points"],
                "source_metric": conv["source_metric"], "evaluation_matrix": conv["matrix"],
                "task_names": conv["task_names"], "stage_steps": conv["stage_steps"]})
    return out


def backfill_growth_from_meta(meta_path: str | os.PathLike, notes: str = "",
                              store_dir: Optional[str | os.PathLike] = None) -> dict[str, Any]:
    """``growth_record_from_meta`` 的语义别名（供自动回填接线调用）。"""
    return growth_record_from_meta(meta_path, notes=notes, store_dir=store_dir)
