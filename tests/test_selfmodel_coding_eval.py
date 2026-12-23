# -*- coding: utf-8 -*-
"""编程评测/语料/成长账本回归测试。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from amika_ng.selfmodel.coding_eval import (
    MICRO_TASKS, extract_code, evaluate_predictions, evaluate_response,
    record_coding_growth, summarize,
)

ROOT = Path(__file__).resolve().parents[1]


def test_extract_code_handles_fences_and_prose():
    assert extract_code("```python\ndef add(a, b):\n    return a + b\n```") == "def add(a, b):\n    return a + b"
    assert extract_code("说明\n def f():\n    return 1\n").startswith("def f()")
    assert extract_code("") == ""


def test_micro_task_correct_code_passes_and_wrong_code_fails():
    task = next(t for t in MICRO_TASKS if t["id"] == "add")
    good = evaluate_response(task, "def add(a, b):\n    return a + b\n")
    bad = evaluate_response(task, "def add(a, b):\n    return a - b\n")
    syntax = evaluate_response(task, "def add(a, b) return a + b")
    assert good["passed"] and good["syntax_ok"] and good["executed"]
    assert not bad["passed"] and bad["syntax_ok"] and bad["executed"]
    assert not syntax["passed"] and not syntax["syntax_ok"]


def test_evaluate_predictions_summarizes_pass_rate_and_categories():
    from tools.p1.build_coding_corpus import SPECS
    solutions = {name: code for name, _desc, code, _cat in SPECS}
    gold = {t["id"]: solutions[t["id"]] for t in MICRO_TASKS}
    res = evaluate_predictions(MICRO_TASKS, gold)
    assert res["n"] == len(MICRO_TASKS) and res["passed"] == len(MICRO_TASKS)
    assert res["pass_rate"] == 1.0
    partial = evaluate_predictions(MICRO_TASKS, {t["id"]: "" for t in MICRO_TASKS})
    assert partial["pass_rate"] == 0.0 and partial["syntax_rate"] == 0.0
    assert set(partial["by_category"]) == {t["category"] for t in MICRO_TASKS}


def test_record_coding_growth_writes_ledger(tmp_path):
    res = summarize([{"passed": True, "syntax_ok": True, "executed": True, "category": "math"}])
    rec = record_coding_growth(res, str(tmp_path), notes="unit-test")
    assert rec["record"]["metrics"]["coding"] == 1.0
    data = json.loads((tmp_path / "growth_ledger.json").read_text(encoding="utf-8"))
    assert data["records"][-1]["metrics"]["coding"] == 1.0


def test_p1_tokenizer_roundtrip_keeps_spaces(tmp_path):
    from tokenizers import Tokenizer
    sys.path.insert(0, str(ROOT / "tools" / "p1"))
    from train import get_tok
    rows = [{"prompt": "def add(a, b):", "response": "return a + b"},
            {"prompt": "def sub(a, b):", "response": "return a - b"}]
    tok = get_tok(str(tmp_path / "tokenizer.json"), rows, 128)
    tok.save(str(tmp_path / "tokenizer.json"))
    loaded = Tokenizer.from_file(str(tmp_path / "tokenizer.json"))
    text = "def add(a, b): return a + b"
    assert loaded.decode(loaded.encode(text).ids) == text


def test_builder_outputs_clean_split_and_mixed_replay(tmp_path):
    out = tmp_path / "corpus"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools/p1/build_coding_corpus.py"),
         "--out-dir", str(out), "--replay-repeat", "1"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    meta = json.loads((out / "coding_corpus_meta.json").read_text(encoding="utf-8"))
    assert meta["train"] > 100 and meta["val"] >= 8
    train = (out / "coding_train.jsonl").read_text(encoding="utf-8").splitlines()
    val = (out / "coding_val.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(train) == meta["train"] and len(val) == meta["val"]
    assert len((out / "coding_train_mixed.jsonl").read_text(encoding="utf-8").splitlines()) == meta["mixed_train"]
    # 固定评测题 prompt 不得进入训练集
    eval_prompts = {t["prompt"] for t in MICRO_TASKS}
    train_prompts = {json.loads(line)["prompt"] for line in train}
    assert not (eval_prompts & train_prompts)
