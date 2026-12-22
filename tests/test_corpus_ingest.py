# -*- coding: utf-8 -*-
"""corpus_ingest 校验器单测：接受/PII拒收/许可拒收/去重/超长。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from corpus_ingest import check, ingest  # noqa: E402


def _w(tmp_path, rows, name="c.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return p


def test_accept_clean_pair():
    ok, reason, clean = check({"prompt": " 你好 ", "response": "你好！我是青龙助手。"})
    assert ok and clean["prompt"] == "你好"


def test_reject_pii():
    for bad in ("打我电话13812345678", "邮箱 a@b.com", "身份证110101199003078515"):
        ok, reason, _ = check({"prompt": bad, "response": "好的"})
        assert not ok and reason == "命中PII", (bad, reason)


def test_reject_license():
    ok, reason, _ = check({"prompt": "x", "response": "y", "license": "GPL-3.0"})
    assert not ok and "许可" in reason


def test_reject_overlong_and_empty():
    assert not check({"prompt": "a" * 2001, "response": "y"})[0]
    assert not check({"prompt": "  ", "response": "y"})[0]


def test_ingest_dedup_and_append(tmp_path):
    src = _w(tmp_path, [
        {"prompt": "你好", "response": "你好！"},
        {"prompt": "你好", "response": "你好！"},          # 批内重复
        {"prompt": "电话13812345678", "response": "好"},   # PII
    ])
    out = tmp_path / "merged.jsonl"
    r1 = ingest([src], out)
    assert r1["accepted"] == 1 and r1["rejected"] == 2
    r2 = ingest([src], out)                              # 跨批去重
    assert r2["accepted"] == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1