# -*- coding: utf-8 -*-
"""recall_metrics 的行为测试：只测公开函数，不测内部实现。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import recall_metrics  # noqa: E402


def test_load_recall_rows_filters_and_counts(tmp_path: Path) -> None:
    jd = tmp_path / "journal"
    jd.mkdir()
    good = {"action": "recall", "query": "口径", "top_k": 5, "hits": 2, "ts": "2026-12-28"}
    bad_json = "{not json"
    missing_field = {"action": "recall", "query": "x", "top_k": 5}
    other_action = {"action": "commit", "query": "y", "top_k": 5, "hits": 0}
    (jd / "a.jsonl").write_text(
        "\n".join([json.dumps(good), bad_json, json.dumps(missing_field), json.dumps(other_action)]),
        encoding="utf-8",
    )
    rows, skipped = recall_metrics.load_recall_rows(jd)
    assert len(rows) == 1
    assert rows[0]["query"] == "口径"
    assert skipped == 2  # bad_json + missing_field


def test_render_empty_gives_no_fabricated_numbers(tmp_path: Path) -> None:
    text = recall_metrics.render([], 0)
    assert "无样本" in text
    assert "命中率：" not in text  # 空数据不得出现具体百分比


def test_render_with_rows_reports_rate(tmp_path: Path) -> None:
    rows = [
        {"query": "a", "top_k": 5, "hits": 1},
        {"query": "b", "top_k": 5, "hits": 0},
        {"query": "c", "top_k": 3, "hits": 2},
    ]
    text = recall_metrics.render(rows, 0)
    assert "总查询数：3" in text
    assert "命中数（hits>0）：2" in text
    assert "66.67%" in text
    assert "| 5 | 2 | 1 | 50.00% |" in text
    assert "| 3 | 1 | 1 | 100.00% |" in text
