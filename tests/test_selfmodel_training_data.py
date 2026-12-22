"""统一训练数据层（training_data）回归测试。"""
from __future__ import annotations

import json

import numpy as np
import pytest

import amika_ng  # noqa: F401  注入主核 numpy
from amika_ng.selfmodel import training_data as td
from amika_ng.selfmodel.corpus import IGNORE_INDEX
from amika_ng.selfmodel.tokenizer import END_ID, SelfTokenizer


def test_collect_text_pairs_merges_all_sources_and_dedupes():
    pairs = td.collect_text_pairs()
    assert len(pairs) > 4000
    assert len(pairs) == len(set(pairs))
    assert all(isinstance(u, str) and isinstance(a, str) and u and a for u, a in pairs)
    builtin = td.collect_text_pairs(include_conversations=False, include_web=False)
    assert len(builtin) == len(td.builtin_text_pairs())
    with_bench = td.collect_text_pairs(include_benchmark=True)
    assert len(with_bench) >= len(pairs)


def test_load_text_jsonl_pairs_field_aliases(tmp_path):
    f = tmp_path / "pairs.jsonl"
    rows = [
        {"user": "u1", "assistant": "a1"},
        {"question": "q2", "answer": "a2"},
        {"prompt": "p3", "response": "r3"},
        {"instruction": "i4", "output": "o4"},
        {"user": "missing"},
        {"user": "", "assistant": "empty"},
    ]
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    assert td.load_text_jsonl_pairs(f) == [
        ("u1", "a1"), ("q2", "a2"), ("p3", "r3"), ("i4", "o4"),
    ]


def test_encode_text_pairs_shapes_targets_and_padding():
    tok = SelfTokenizer()
    pairs = [("你好", "世界"), ("hello", "world and more tokens")]
    out = td.encode_text_pairs(pairs, tokenizer=tok, max_seq=64)
    ids, tgt, lens = out["input_ids"], out["targets"], out["lengths"]
    width = int(lens.max())
    assert width <= 64
    assert ids.shape == tgt.shape == (2, width)
    assert str(ids.dtype) == str(tgt.dtype) == "int64"
    assert lens[0] < lens[1] <= 64
    for i, (user, assistant) in enumerate(pairs):
        n = int(lens[i])
        assert np.all(ids[i, n:] == tok.pad_id if hasattr(tok, "pad_id") else ids[i, n:] == 0)
        assert np.all(tgt[i, n:] == IGNORE_INDEX)
        assert END_ID in ids[i, :n]
        # prompt 段目标为 IGNORE_INDEX，answer 段有监督信号
        assert IGNORE_INDEX in tgt[i, :n]
        assert np.any(tgt[i, :n] != IGNORE_INDEX)


def test_iter_text_batches_covers_dataset_and_shuffle_is_deterministic():
    tok = SelfTokenizer()
    pairs = [(f"问题{i}", f"回答{i}") for i in range(10)]
    batches = list(td.iter_text_batches(pairs, tokenizer=tok, batch_size=4, max_seq=48))
    assert [b[0].shape[0] for b in batches] == [4, 4, 2]
    total = sum(int(ids.shape[0]) for ids, _ in batches)
    assert total == 10
    for ids, tgt in batches:
        assert ids.shape == tgt.shape and str(ids.dtype) == "int64"
    a = [x[0].tolist() for x in td.iter_text_batches(pairs, tokenizer=tok, batch_size=4, max_seq=48, shuffle=True, seed=7)]
    b = [x[0].tolist() for x in td.iter_text_batches(pairs, tokenizer=tok, batch_size=4, max_seq=48, shuffle=True, seed=7)]
    assert a == b
    with pytest.raises(ValueError):
        list(td.iter_text_batches(pairs, batch_size=0))
    with pytest.raises(ValueError):
        td.encode_text_pairs(pairs, max_seq=0)


def test_speech_records_and_summary_cover_project_data():
    summary = td.speech_data_summary()
    records = td.collect_speech_records()
    assert summary["manifest_files"] >= 40
    assert len(records) == summary["speech_records"] > 1000
    for r in records[:20]:
        assert r["text"] and r["lang"] and r["audio"]
    limited = td.collect_speech_records(max_records=25)
    assert len(limited) == 25
    deduped = td.collect_speech_records()
    keys = [(r["audio"], r["text"]) for r in deduped]
    assert len(keys) == len(set(keys))


def test_all_training_data_summary_and_export():
    info = td.all_training_data_summary()
    assert info["schema"] == td.TRAINING_DATA_SCHEMA == "amika-training-data-v1"
    assert info["total_text_pairs"] == info["text"]["merged_text_pairs"]
    assert info["total_speech_records"] == info["speech"]["speech_records"]
    assert amika_ng.selfmodel.TRAINING_DATA_SCHEMA == td.TRAINING_DATA_SCHEMA
    for name in ("collect_text_pairs", "encode_text_pairs", "iter_text_batches",
                 "collect_speech_records", "all_training_data_summary",
                 "text_data_summary", "speech_data_summary"):
        assert name in amika_ng.selfmodel.__all__
        assert hasattr(amika_ng.selfmodel, name)