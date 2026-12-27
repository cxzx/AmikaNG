"""图文检索评测脚本的指标测试（recall@k 必须自己算对，否则数字没意义）。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "eval_mm", ROOT / "scripts" / "eval_multimodal_retrieval.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["eval_mm"] = mod
    spec.loader.exec_module(mod)
    return mod


mm = _load()


def test_perfect_similarity_gives_full_recall():
    sim = np.eye(4)
    rec = mm.recall_at_k(sim, ks=(1, 2))
    assert rec["i2t_recall@1"] == 1.0 and rec["t2i_recall@1"] == 1.0
    assert rec["i2t_recall@2"] == 1.0


def test_reversed_similarity_gives_zero_recall_at_1():
    sim = np.fliplr(np.eye(4))          # 完全反着排：对角永远排在最后
    rec = mm.recall_at_k(sim, ks=(1,))
    assert rec["i2t_recall@1"] == 0.0 and rec["t2i_recall@1"] == 0.0


def test_half_correct_recall():
    sim = np.array([[5.0, 0.0], [5.0, 0.0]])   # 两条文本都更偏向图 0
    rec = mm.recall_at_k(sim, ks=(1,))
    assert rec["i2t_recall@1"] == 0.5          # 图 0 命中，图 1 未命中
    assert rec["t2i_recall@1"] == 0.5          # 文本 0 命中（图 0 排第一），文本 1 未命中
    assert 0.0 <= rec["t2i_recall@1"] <= 1.0


def test_dataset_shapes_and_labels():
    imgs, texts, labels = mm.make_dataset()
    assert imgs.shape[1:] == (mm.SIZE, mm.SIZE, 3)
    assert len(labels) == imgs.shape[0] == texts.shape[0]
    assert texts.max() < mm.VOCAB
    assert imgs.min() >= 0.0 and imgs.max() <= 1.0


def test_shape_masks_are_distinct():
    masks = [mm.shape_mask(s) for s in range(mm.SHAPES)]
    for i in range(len(masks)):
        for j in range(i + 1, len(masks)):
            assert not np.allclose(masks[i], masks[j])
    assert all(m.sum() > 0 for m in masks)