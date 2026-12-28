# -*- coding: utf-8 -*-
"""T587 冒烟：回填脚本产出真实 schema 的 trace。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.backfill_trace import backfill  # noqa: E402


def _write(tmp_path, name, rows):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return p


def test_backfill_smoke(tmp_path):
    usage = _write(tmp_path, "usage.jsonl", [{
        "ts": "2026-12-24 11:26:33", "day": "2026-12-24", "member": "bailu",
        "model": "gpt-6.1-sol", "prompt_tokens": 2361, "completion_tokens": 440,
        "total_tokens": 2801, "yuan": 0.0, "tag": "T110-smoke"}])
    journal = _write(tmp_path, "journal.jsonl", [
        {"ts": "2026-12-24 02:59:36", "event": "dispatch", "member": "changeng",
         "model": "copilot", "tag": "ask", "seconds": 15.1, "out": "x.md"},
        {"ts": "2026-12-24 03:04:28", "event": "loop_start", "interval": 120},
        "CLIXML garbage line",
    ])
    out = tmp_path / "traces.jsonl"
    rows = backfill(usage, journal, out)
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3  # 1 usage + 2 journal，垃圾行被跳过
    spans = [r for r in rows if r["kind"] == "span"]
    events = [r for r in rows if r["kind"] == "event"]
    assert len(spans) == 1 and len(events) == 2
    assert spans[0]["name"] == "llm.usage"
    assert spans[0]["prompt_tokens"] == 2361
    assert events[0]["name"] == "dispatch" and events[0]["seconds"] == 15.1
    # 按时间排序：journal 最早行在前
    assert rows[0]["ts"] == "2026-12-24 02:59:36"
