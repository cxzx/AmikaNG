"""最新文献窗口（昨天+今天）与训练问答导出的离线断言。"""
from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("harvest_literature", ROOT / "scripts" / "harvest_literature.py")
hl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hl)


def test_date_window_is_yesterday_and_today():
    assert hl.date_window(2, today=date(2026, 12, 28)) == ("2026-12-27", "2026-12-28")
    assert hl.date_window(1, today=date(2026, 12, 28)) == ("2026-12-28", "2026-12-28")
    assert hl.in_window("2026-12-28T09:00:00Z", date(2026, 12, 27), date(2026, 12, 28))
    assert not hl.in_window("2025", date(2026, 12, 27), date(2026, 12, 28))
    assert not hl.in_window("", date(2026, 12, 27), date(2026, 12, 28))


def test_harvest_recent_uses_all_sources_and_keeps_only_window(tmp_path, monkeypatch):
    long_abs = "continual learning and catastrophic forgetting study " + "a" * (hl.MIN_TEXT + 30)
    calls = []

    def src_one(q, size=None, date_from="", date_to="", sort_by=""):
        calls.append(("one", date_from, date_to, sort_by))
        return {"results": [
            {"title": "Old Paper", "abstract": long_abs, "doi": "10.1/old", "date": "2026-12-20"},
            {"title": "Today Paper", "abstract": long_abs, "doi": "10.1/today", "date": "2026-12-28",
             "authors": ["A"], "source": "Venue", "db": "Europe PMC", "link": "https://doi.org/10.1/today"},
        ]}

    def src_two(q, size=None, date_from="", date_to="", sort_by=""):
        calls.append(("two", date_from, date_to, sort_by))
        return {"results": [
            {"title": "Yesterday Paper", "abstract": long_abs, "doi": "10.1/yest", "date": "2026-12-27",
             "authors": ["B"], "source": "arXiv", "db": "arXiv", "link": "https://arxiv.org/abs/1"},
            {"title": "Today dup", "abstract": long_abs, "doi": "10.1/TODAY", "date": "2026-12-28"},
        ]}

    monkeypatch.setattr(hl, "SOURCES", (("one", src_one), ("two", src_two)))
    monkeypatch.setattr(hl.time, "sleep", lambda s: None)
    out = tmp_path / "recent.jsonl"
    stats = hl.harvest(["continual learning"], 10, out, sleep_s=0, recent_days=2, today=date(2026, 12, 28))
    assert stats["window"] == ["2026-12-27", "2026-12-28"]
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [r["title"] for r in rows] == ["Today Paper", "Yesterday Paper"]
    assert {r["source"] for r in rows} == {"one", "two"}
    assert len(calls) == 2 and all(c[1:] == ("2026-12-27", "2026-12-28", "date") for c in calls)


def test_export_training_pairs_includes_abstract_content(tmp_path):
    long_abs = "b" * (hl.MIN_TEXT + 60)
    rows = [{
        "title": "Recent Paper", "authors": ["A", "B"], "venue": "arXiv", "date": "2026-12-28",
        "db": "arXiv", "source": "arxiv", "url": "https://arxiv.org/abs/1", "abstract": long_abs,
        "query": "continual learning",
    }]
    out = tmp_path / "paper_pairs.jsonl"
    st = hl.export_training_pairs(rows, out)
    assert st["pairs"] == 2
    items = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    assert any("主要研究了什么" in x["user"] and long_abs[:40] in x["assistant"] for x in items)