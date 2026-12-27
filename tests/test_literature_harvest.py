"""文献采集落地的离线断言：去重指纹、过短过滤、来源字段齐全。"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("harvest_literature", ROOT / "scripts" / "harvest_literature.py")
hl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hl)


def test_norm_key_prefers_doi_then_pmid_then_title():
    assert hl.norm_key({"doi": "10.1/ABC "}) == "doi:10.1/abc"
    assert hl.norm_key({"pmid": "123"}) == "pmid:123"
    a = hl.norm_key({"title": "A Multimodal Model!"})
    b = hl.norm_key({"title": "a multimodal   model"})
    assert a == b and a.startswith("title:")


def test_as_text_drops_short_abstracts():
    assert hl.as_text({"title": "T", "abstract": "太短"}) == ""
    long = "x" * (hl.MIN_TEXT + 5)
    text = hl.as_text({"title": "A title", "abstract": long})
    assert text.startswith("A title") and long in text


def test_existing_keys_reads_previous_runs(tmp_path):
    f = tmp_path / "c.jsonl"
    f.write_text(json.dumps({"key": "doi:1"}) + "\n" + json.dumps({"key": "pmid:2"}) + "\n", encoding="utf-8")
    assert hl.existing_keys(f) == {"doi:1", "pmid:2"}
    assert hl.existing_keys(tmp_path / "missing.jsonl") == set()


def test_harvest_writes_provenance_and_dedupes(tmp_path, monkeypatch):
    long_abs = "y" * (hl.MIN_TEXT + 20)
    fake = {"results": [
        {"title": "Paper One", "abstract": long_abs, "doi": "10.9/one", "db": "Europe PMC",
         "link": "https://doi.org/10.9/one", "date": "2026", "open_access": True},
        {"title": "Paper One dup", "abstract": long_abs, "doi": "10.9/ONE"},
        {"title": "Too short", "abstract": "no"},
    ]}
    monkeypatch.setattr(hl, "SOURCES", (("europepmc", lambda q, size=None: fake),))
    monkeypatch.setattr(hl.time, "sleep", lambda s: None)
    out = tmp_path / "lit.jsonl"
    stats = hl.harvest(["topic-a", "topic-b"], 5, out, sleep_s=0)
    rows = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 1, rows  # 同一 DOI 只留一条
    assert stats["added"] == 1 and stats["skipped_short"] == 2
    row = rows[0]
    for field in ("key", "text", "db", "source", "url", "query", "license", "fetched_at"):
        assert field in row, field
    assert row["license"] == "open-access"
    # 再跑一次不会重复追加
    hl.harvest(["topic-a"], 5, out, sleep_s=0)
    assert len([l for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]) == 1