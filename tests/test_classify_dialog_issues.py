# -*- coding: utf-8 -*-
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from classify_dialog_issues import classify_text, classify_file, to_epoch  # noqa: E402


def test_four_categories_hit():
    cases = {
        "irrelevant_answer": "这回答完全答非所问，跑题了",
        "too_slow": "等了半天，响应太慢还超时",
        "tone_mismatch": "语气太机械，情绪不搭，像机器人",
        "interruption_loss": "我打断之后它忘了刚才的任务，上下文丢失",
    }
    for cat, text in cases.items():
        assert cat in classify_text(text), text


def test_clean_text_no_hits():
    assert classify_text("请问今天的天气如何？好的，收到。") == []


def test_jsonl_file_counting(tmp_path):
    f = tmp_path / "dialog.jsonl"
    rows = [
        {"text": "答非所问，跑题了"},
        {"text": "太慢了，超时"},
        {"text": "正常对话，没问题"},
        {"text": "打断后上下文丢失，重头来"},
        {"text": "语气不耐烦，情绪不搭"},
    ]
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    result = classify_file(f)
    assert result["total_records"] == 5
    assert result["counts"]["irrelevant_answer"] == 1
    assert result["counts"]["too_slow"] == 1
    assert result["counts"]["tone_mismatch"] == 1
    assert result["counts"]["interruption_loss"] == 1


def test_to_epoch():
    assert to_epoch(1700000000) == 1700000000.0
    assert to_epoch("2026-12-30T04:09:00") > 0
    assert to_epoch("garbage") == 0.0
    assert to_epoch(None) == 0.0
