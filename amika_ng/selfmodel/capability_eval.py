"""能力/工具调用评测（clean-room 自研，纯标准库）。

检查 P1 模型能否把用户需求映射为 ReAct-JSON 工具调用：
  {"tool": "<能力名>", "arguments": {...}}
固定评测 prompt 与训练模板分离，避免评测泄漏。
"""
from __future__ import annotations

from collections import Counter
import re
from typing import Any, Iterable, Optional

from ..agent import extract_json_object
from .capabilities import CAPABILITY_SPECS

EVAL_TEMPLATE = "请根据用户需求选择最合适的能力：{desc}。只输出工具调用 JSON。"


def capability_specs() -> list[dict[str, Any]]:
    return [dict(s) for s in CAPABILITY_SPECS if isinstance(s, dict) and s.get("name")]


def build_eval_tasks(specs: Optional[Iterable[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    rows = list(specs) if specs is not None else capability_specs()
    tasks = []
    for s in rows:
        name = str(s.get("name") or "").strip()
        desc = str(s.get("desc") or name).strip()
        if not name:
            continue
        tasks.append({
            "id": name,
            "prompt": EVAL_TEMPLATE.format(desc=desc),
            "expected": name,
            "category": str(s.get("category") or "unknown"),
            "description": desc,
        })
    return tasks


def parse_tool_call(response: Any) -> Optional[dict[str, Any]]:
    return extract_json_object(str(response or ""))


def evaluate_tool_selection(responses: Any, tasks: Optional[Iterable[dict[str, Any]]] = None) -> dict[str, Any]:
    """responses 可以是 {capability_name: text} 或与 tasks 对齐的列表。"""
    task_list = list(tasks) if tasks is not None else build_eval_tasks()
    if isinstance(responses, dict):
        pred_iter = [responses.get(t["id"], "") for t in task_list]
    else:
        pred_iter = list(responses or [])
        if len(pred_iter) < len(task_list):
            pred_iter += [""] * (len(task_list) - len(pred_iter))
    records = []
    cats: dict[str, Counter] = {}
    for task, raw in zip(task_list, pred_iter):
        obj = parse_tool_call(raw)
        called = ""
        if isinstance(obj, dict):
            called = str(obj.get("tool") or "").strip()
        ok = bool(called) and called == task["expected"]
        json_ok = isinstance(obj, dict) and "tool" in obj
        rec = {
            "id": task["id"],
            "expected": task["expected"],
            "called": called,
            "passed": ok,
            "json_valid": json_ok,
            "category": task.get("category", "unknown"),
            "response": str(raw or ""),
        }
        records.append(rec)
        c = rec["category"]
        cats.setdefault(c, Counter())
        cats[c]["n"] += 1
        cats[c]["passed"] += int(ok)
    n = len(records)
    passed = sum(r["passed"] for r in records)
    json_valid = sum(r["json_valid"] for r in records)
    return {
        "ok": True,
        "n": n,
        "passed": passed,
        "accuracy": round(passed / n, 4) if n else 0.0,
        "json_valid_rate": round(json_valid / n, 4) if n else 0.0,
        "by_category": {
            c: {"n": v["n"], "passed": v["passed"],
                "accuracy": round(v["passed"] / v["n"], 4) if v["n"] else 0.0}
            for c, v in sorted(cats.items())
        },
        "records": records,
        "note": "工具选择准确率：要求模型输出 ReAct-JSON 且 tool 精确等于能力名；不代表参数执行成功率。",
    }


def _normalize_text(text: Any) -> str:
    return "".join(re.findall(r"[0-9a-zA-Z\u4e00-\u9fff.]+", str(text or "").lower()))


def _bigrams(text: str) -> set[str]:
    s = _normalize_text(text)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def description_recall(expected: str, response: Any) -> float:
    """描述记忆召回：目标描述字符二元组在回答中被覆盖的比例。"""
    exp = _bigrams(expected)
    if not exp:
        return 0.0
    got = _bigrams(response)
    return round(len(exp & got) / len(exp), 4)


def build_knowledge_tasks(specs: Optional[Iterable[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """不调用工具箱，直接检查模型权重是否知道全部 165 项能力。"""
    rows = list(specs) if specs is not None else capability_specs()
    tasks = []
    for s in rows:
        name = str(s.get("name") or "").strip()
        desc = str(s.get("desc") or name).strip()
        category = str(s.get("category") or "未分类").strip()
        if not name:
            continue
        tasks.append({
            "id": f"{name}::name_from_desc", "capability": name, "kind": "name_from_desc",
            "prompt": f"如果用户需要「{desc}」，你会用哪项能力？直接回答能力名。",
            "expected": name, "description": desc, "category": category,
            "max_new": 32,
        })
        tasks.append({
            "id": f"{name}::desc_from_name", "capability": name, "kind": "desc_from_name",
            "prompt": f"请介绍你的能力「{name}」。",
            "expected": desc, "description": desc, "category": category,
            "max_new": 96,
        })
        tasks.append({
            "id": f"{name}::category_from_name", "capability": name, "kind": "category_from_name",
            "prompt": f"能力「{name}」属于什么分类？能做什么？",
            "expected": category, "description": desc, "category": category,
            "max_new": 96,
        })
    return tasks


def evaluate_capability_knowledge(responses: Any,
                                  tasks: Optional[Iterable[dict[str, Any]]] = None) -> dict[str, Any]:
    """评估无工具箱的能力知识：名称回忆、描述回忆、分类回忆。"""
    task_list = list(tasks) if tasks is not None else build_knowledge_tasks()
    if isinstance(responses, dict):
        pred_iter = [responses.get(t["id"], "") for t in task_list]
    else:
        pred_iter = list(responses or [])
        if len(pred_iter) < len(task_list):
            pred_iter += [""] * (len(task_list) - len(pred_iter))
    records = []
    kinds: dict[str, Counter] = {}
    cats: dict[str, Counter] = {}
    for task, raw in zip(task_list, pred_iter):
        text = str(raw or "")
        norm = _normalize_text(text)
        kind = task.get("kind", "unknown")
        recall = 1.0
        if kind == "name_from_desc":
            ok = _normalize_text(task["expected"]) in norm
        elif kind == "desc_from_name":
            recall = description_recall(str(task["expected"]), text)
            ok = recall >= 0.6
        elif kind == "category_from_name":
            recall = description_recall(str(task.get("description") or ""), text)
            ok = _normalize_text(task["expected"]) in norm and recall >= 0.5
        else:
            ok = False
        rec = {
            "id": task["id"], "capability": task.get("capability", task["id"]),
            "kind": kind, "expected": task["expected"], "passed": ok,
            "recall": recall, "category": task.get("category", "unknown"),
            "response": text,
        }
        records.append(rec)
        kinds.setdefault(kind, Counter())
        kinds[kind]["n"] += 1
        kinds[kind]["passed"] += int(ok)
        c = rec["category"]
        cats.setdefault(c, Counter())
        cats[c]["n"] += 1
        cats[c]["passed"] += int(ok)
    n = len(records)
    passed = sum(r["passed"] for r in records)
    return {
        "ok": True,
        "n": n,
        "passed": passed,
        "accuracy": round(passed / n, 4) if n else 0.0,
        "by_kind": {
            k: {"n": v["n"], "passed": v["passed"],
                "accuracy": round(v["passed"] / v["n"], 4) if v["n"] else 0.0}
            for k, v in sorted(kinds.items())
        },
        "by_category": {
            c: {"n": v["n"], "passed": v["passed"],
                "accuracy": round(v["passed"] / v["n"], 4) if v["n"] else 0.0}
            for c, v in sorted(cats.items())
        },
        "records": records,
        "note": "无工具箱能力知识评测：要求模型权重直接回答能力名、描述或分类；desc_from_name 按字符二元组召回≥0.6 判通过。",
    }


__all__ = ["EVAL_TEMPLATE", "capability_specs", "build_eval_tasks",
           "parse_tool_call", "evaluate_tool_selection",
           "build_knowledge_tasks", "evaluate_capability_knowledge",
           "description_recall"]
