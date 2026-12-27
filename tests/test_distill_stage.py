"""训练必经蒸馏阶段：自研超模训练必须包含蒸馏，且这条不能被配置悄悄关掉。"""
import json

import pytest

from amika_ng.selfmodel import train as T


def _paths(tmp_path):
    return {"dir": tmp_path, "conversations": tmp_path / "conversations.jsonl",
            "model": tmp_path / "model.npz", "tokenizer": tmp_path / "tokenizer.json",
            "meta": tmp_path / "meta.json"}


def test_distill_stage_pulls_teacher_pairs_by_default(tmp_path):
    pairs, meta = T.distill_stage_pairs({}, _paths(tmp_path))
    assert meta["stage"] == "distill"
    assert meta["required"] is True
    assert meta["pairs"] == len(pairs) >= 40
    assert meta["sources"]["teacher_pairs"] >= 40


def test_distill_stage_reads_distilled_conversations(tmp_path):
    p = _paths(tmp_path)
    rows = [
        {"user": "蒸馏问一", "assistant": "蒸馏答一", "source": "distill:teacher"},
        {"user": "普通问", "assistant": "普通答", "source": "user"},
    ]
    p["conversations"].write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                                  encoding="utf-8")
    pairs, meta = T.distill_stage_pairs({}, p)
    assert ("蒸馏问一", "蒸馏答一") in pairs
    assert all(u != "普通问" for u, _ in pairs)
    assert meta["sources"]["conversations"] == 1


def test_distill_stage_required_cannot_be_skipped_silently(tmp_path):
    """配了 required 但一条蒸馏语料都没有 → 直接报错，不许"没蒸馏也算训练过"。"""
    with pytest.raises(T.DistillRequiredError):
        T.distill_stage_pairs({}, _paths(tmp_path), min_pairs=10_000, required=True)


def test_distill_stage_explicitly_optional(tmp_path):
    pairs, meta = T.distill_stage_pairs({}, _paths(tmp_path), min_pairs=10_000, required=False)
    assert meta["required"] is False
    assert meta["pairs"] == len(pairs)

def test_selfmade_corpus_feeds_distill_stage(tmp_path):
    """自造语料（规则生成，不抄第三方）要进蒸馏阶段，并带正确答案。"""
    from amika_ng.selfmodel import selfmade_corpus as SC

    pairs = SC.all_pairs()
    assert len(pairs) >= 100
    table = dict(pairs)
    for a, b in SC.CHECK_PRODUCTS:
        assert table[f"{a} 乘以 {b} 等于多少？"] == f"{a} × {b} = {a * b}"
    _, meta = T.distill_stage_pairs({}, _paths(tmp_path))
    assert meta["sources"].get("selfmade", 0) >= 100
