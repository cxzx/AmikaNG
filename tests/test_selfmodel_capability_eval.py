# -*- coding: utf-8 -*-
"""全能力工具选择评测与语料构建测试。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from amika_ng.selfmodel.capability_eval import (
    build_eval_tasks, capability_specs, evaluate_tool_selection, parse_tool_call,
    build_knowledge_tasks, evaluate_capability_knowledge, description_recall,
)

ROOT = Path(__file__).resolve().parents[1]


def test_eval_tasks_cover_all_registered_capabilities():
    specs = capability_specs()
    tasks = build_eval_tasks()
    assert len(specs) >= 160 and len(tasks) == len(specs)
    assert len({t["id"] for t in tasks}) == len(tasks)
    assert all(t["prompt"].startswith("请根据用户需求") for t in tasks)


def test_parse_and_evaluate_tool_selection():
    obj = parse_tool_call('```json\n{"tool":"voice.speak","arguments":{}}\n```')
    assert obj["tool"] == "voice.speak"
    tasks = [
        {"id": "a", "expected": "voice.speak", "category": "语音"},
        {"id": "b", "expected": "vision.image", "category": "视觉"},
        {"id": "c", "expected": "memory.recall", "category": "长期记忆"},
    ]
    res = evaluate_tool_selection({
        "a": '{"tool":"voice.speak","arguments":{}}',
        "b": '{"tool":"voice.speak","arguments":{}}',
        "c": "我不会输出 JSON",
    }, tasks)
    assert res["n"] == 3 and res["passed"] == 1
    assert res["accuracy"] == round(1 / 3, 4)
    assert res["json_valid_rate"] == round(2 / 3, 4)
    assert res["by_category"]["语音"]["passed"] == 1
    assert res["by_category"]["视觉"]["passed"] == 0


def test_builder_makes_all_capability_and_special_rows(tmp_path):
    out = tmp_path / "cap"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools/p1/build_capability_corpus.py"),
         "--out-dir", str(out), "--capability-repeat", "1", "--general-corpus", str(tmp_path / "none.jsonl")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    meta = json.loads((out / "capability_corpus_meta.json").read_text(encoding="utf-8"))
    assert meta["capabilities"] == len(capability_specs())
    assert meta["train"] > 500 and meta["val"] >= 8
    assert {"capability_tool", "capability_knowledge", "emotion_action", "memory_use",
            "agent_plan", "digital_human"} <= set(meta["sources"])
    train = [json.loads(l) for l in (out / "capability_train.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    eval_prompts = {t["prompt"] for t in build_eval_tasks()}
    assert not (eval_prompts & {r["prompt"] for r in train})
    assert any('"tool"' in r["response"] for r in train)
    assert any('"emotion"' in r["response"] for r in train)


def test_knowledge_tasks_and_eval_cover_all_capabilities():
    tasks = build_knowledge_tasks()
    assert len(tasks) == len(capability_specs()) * 3
    assert {t["kind"] for t in tasks} == {"name_from_desc", "desc_from_name", "category_from_name"}
    assert description_recall("任务型工具 Agent（自动多步调用工具）",
                              "「agent.run」（推理与规划）：任务型工具 Agent（自动多步调用工具）。") >= 0.9
    preds = {}
    for t in tasks[:3]:
        cap = t["capability"]
        if t["kind"] == "name_from_desc":
            preds[t["id"]] = cap
        elif t["kind"] == "desc_from_name":
            preds[t["id"]] = f"「{cap}」（{t['category']}）：{t['description']}。"
        else:
            preds[t["id"]] = f"「{cap}」属于「{t['category']}」能力，作用是：{t['description']}。"
    res = evaluate_capability_knowledge(preds, tasks[:3])
    assert res["n"] == 3 and res["passed"] == 3 and res["accuracy"] == 1.0
    assert set(res["by_kind"]) == {"name_from_desc", "desc_from_name", "category_from_name"}
