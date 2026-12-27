"""医学语料切分的完整性：留出集绝不能出现在训练集里。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TRAIN = ROOT / "data" / "corpus_papers" / "medical_train.jsonl"
TEST = ROOT / "data" / "corpus_papers" / "medical_test.jsonl"
MERGED = ROOT / "data" / "corpus_pt_medical" / "passages.jsonl"


def _rows(p: Path):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.mark.skipif(not (TRAIN.is_file() and TEST.is_file()), reason="医学语料未生成")
def test_no_overlap_between_train_and_holdout():
    train = {str(r.get("abstract") or "")[:120] for r in _rows(TRAIN)}
    test = {str(r.get("abstract") or "")[:120] for r in _rows(TEST)}
    assert test, "留出集为空"
    assert not (train & test), f"留出集与训练集重叠 {len(train & test)} 条"


@pytest.mark.skipif(not TEST.is_file(), reason="医学语料未生成")
def test_holdout_size():
    assert len(_rows(TEST)) == 40


@pytest.mark.skipif(not (MERGED.is_file() and TRAIN.is_file()), reason="合并语料未生成")
def test_merged_contains_medical_train():
    merged = _rows(MERGED)
    texts = {str(r.get("text") or "")[:120] for r in merged}
    miss = [r for r in _rows(TRAIN) if str(r.get("abstract") or "")[:120] not in texts]
    assert len(miss) <= len(_rows(TRAIN)) * 0.02, f"医学训练样本缺失 {len(miss)} 条"