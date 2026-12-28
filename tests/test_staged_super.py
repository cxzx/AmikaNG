"""两阶段训练脚本的纯函数测试（不跑真实训练，避免 CI 里烧 CPU）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from train_staged_super import load_passage_pairs, prepare_store  # noqa: E402


def test_load_passage_pairs_splits_halves(tmp_path):
    p = tmp_path / "passages.jsonl"
    body = "前半句写在这里足够长可以切分" * 2 + "后半句也要足够长才行" * 2
    p.write_text(json.dumps({"text": body, "src": "x.md"}, ensure_ascii=False) + "\n", encoding="utf-8")
    pairs = load_passage_pairs(p, min_chars=10)
    assert len(pairs) == 1
    head, tail = pairs[0]
    assert head and tail and (head + tail) != ""
    assert len(head) >= 12 and len(tail) >= 12


def test_load_passage_pairs_skips_short_and_bad_lines(tmp_path):
    p = tmp_path / "passages.jsonl"
    p.write_text("\n".join([
        "not json",
        json.dumps({"text": "太短"}, ensure_ascii=False),
        json.dumps({"content": "另一段够长的正文内容" * 3}, ensure_ascii=False),
    ]) + "\n", encoding="utf-8")
    pairs = load_passage_pairs(p, min_chars=20)
    assert len(pairs) == 1


def test_load_passage_pairs_missing_file(tmp_path):
    assert load_passage_pairs(tmp_path / "nope.jsonl") == []


def test_prepare_store_copies_only_existing(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "model.npz").write_bytes(b"x" * 16)
    (src / "tokenizer_bpe8192.json").write_text("{}", encoding="utf-8")
    dst = tmp_path / "dst"
    copied = prepare_store(src, dst)
    assert set(copied) == {"model.npz", "tokenizer_bpe8192.json"}
    assert (dst / "model.npz").read_bytes() == b"x" * 16
    assert (src / "model.npz").exists()          # 现役目录只读，不被搬走