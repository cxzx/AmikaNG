"""T149: P1RuntimeLM 词表口径统一与越界 token id 防护测试。

覆盖点：
1. attach_tokenizer_vocab 拒绝 tokenizer vocab > model vocab / 非正数
2. vocab 统一后 forward/generate 对越界 token id 的拒绝与合法 id 的正常前向
3. summary() 的 tokenizer_vocab_size / model_vocab_size / vocab_unified /
   effective_vocab_size 状态字段（含 tokenizer 与 model 词表不一致场景）

纯标准库 unittest 编写，`python tests/test_p1_runtime_vocab_guard.py` 可直接执行，
有 pytest 的环境下同样可被收集。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

# 仓库根入 path，保证 tests 目录下直接执行也能导入 amika_ng
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from amika_ng.selfmodel.p1_runtime import P1RuntimeLM  # noqa: E402

VOCAB = 10
D_MODEL = 8
N_LAYERS = 1
N_HEADS = 2
D_FF = 16
MAX_SEQ = 8


def make_config() -> dict:
    return {"vocab": VOCAB, "d_model": D_MODEL, "n_layers": N_LAYERS,
            "n_heads": N_HEADS, "d_ff": D_FF, "max_seq": MAX_SEQ, "dropout": 0.0}


def make_params(seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    p: dict = {}
    p["emb.weight"] = rng.normal(size=(VOCAB, D_MODEL)).astype(np.float32)
    p["pos.weight"] = rng.normal(size=(MAX_SEQ, D_MODEL)).astype(np.float32)
    p["ln_f.weight"] = np.ones(D_MODEL, dtype=np.float32)
    p["ln_f.bias"] = np.zeros(D_MODEL, dtype=np.float32)
    p["head.weight"] = rng.normal(size=(VOCAB, D_MODEL)).astype(np.float32)
    for i in range(N_LAYERS):
        pre = f"blocks.{i}."
        p[pre + "ln1.weight"] = np.ones(D_MODEL, dtype=np.float32)
        p[pre + "ln1.bias"] = np.zeros(D_MODEL, dtype=np.float32)
        p[pre + "qkv.weight"] = (rng.normal(size=(3 * D_MODEL, D_MODEL)) * 0.05).astype(np.float32)
        p[pre + "proj.weight"] = (rng.normal(size=(D_MODEL, D_MODEL)) * 0.05).astype(np.float32)
        p[pre + "ln2.weight"] = np.ones(D_MODEL, dtype=np.float32)
        p[pre + "ln2.bias"] = np.zeros(D_MODEL, dtype=np.float32)
        p[pre + "ff1.weight"] = (rng.normal(size=(D_FF, D_MODEL)) * 0.05).astype(np.float32)
        p[pre + "ff1.bias"] = np.zeros(D_FF, dtype=np.float32)
        p[pre + "ff2.weight"] = (rng.normal(size=(D_MODEL, D_FF)) * 0.05).astype(np.float32)
        p[pre + "ff2.bias"] = np.zeros(D_MODEL, dtype=np.float32)
    return p


def make_model() -> P1RuntimeLM:
    return P1RuntimeLM(make_config(), make_params())


class TestAttachTokenizerVocab(unittest.TestCase):
    def test_attach_valid_smaller_vocab(self):
        m = make_model()
        ret = m.attach_tokenizer_vocab(8)
        self.assertEqual(ret, 8)
        self.assertEqual(m.tokenizer_vocab_size, 8)
        self.assertEqual(m.cfg["tokenizer_vocab"], 8)

    def test_attach_equal_vocab_ok(self):
        m = make_model()
        ret = m.attach_tokenizer_vocab(VOCAB)
        self.assertEqual(ret, VOCAB)

    def test_attach_larger_than_model_rejected(self):
        m = make_model()
        with self.assertRaises(ValueError):
            m.attach_tokenizer_vocab(VOCAB + 1)
        # 失败后不应写入状态
        self.assertIsNone(m.tokenizer_vocab_size)
        self.assertNotIn("tokenizer_vocab", m.cfg)

    def test_attach_non_positive_rejected(self):
        m = make_model()
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                m.attach_tokenizer_vocab(bad)


class TestOutOfRangeTokenIds(unittest.TestCase):
    """vocab 统一后，越界 token id 必须被拒绝、合法 id 正常前向。"""

    def test_forward_legal_ids_ok(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        out = m.forward(np.array([0, 3, 7], dtype=np.int64))
        self.assertEqual(out.shape, (1, 3, VOCAB))
        self.assertTrue(np.all(np.isfinite(out)))

    def test_forward_id_at_model_vocab_boundary_rejected(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        with self.assertRaises(ValueError):
            m.forward(np.array([VOCAB], dtype=np.int64))  # id == vocab_size，越界

    def test_forward_negative_id_rejected(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        with self.assertRaises(ValueError):
            m.forward(np.array([-1, 2], dtype=np.int64))

    def test_forward_id_between_tokenizer_and_model_vocab_allowed(self):
        # 文档口径：权重词表可以大于 tokenizer（尾部为预留行），
        # id=9 < model vocab(10) 且 >= tokenizer vocab(8)，应被前向接受而非拒绝。
        m = make_model()
        m.attach_tokenizer_vocab(8)
        out = m.forward(np.array([9], dtype=np.int64))
        self.assertEqual(out.shape, (1, 1, VOCAB))

    def test_generate_out_of_range_prompt_rejected(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        with self.assertRaises(ValueError):
            m.generate([VOCAB, 1], max_new_tokens=1)

    def test_generate_legal_prompt_ok(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        r = m.generate([1, 2], max_new_tokens=2, stop_ids=())
        self.assertEqual(r["completion_tokens"], 2)
        self.assertTrue(all(0 <= i < m.vocab_size for i in r["new_ids"]))


class TestSummaryVocabFields(unittest.TestCase):
    def test_summary_before_attach(self):
        m = make_model()
        s = m.summary()
        self.assertIsNone(s["tokenizer_vocab_size"])
        self.assertEqual(s["model_vocab_size"], VOCAB)
        self.assertEqual(s["vocab_size"], VOCAB)
        self.assertTrue(s["vocab_unified"])
        self.assertEqual(s["effective_vocab_size"], VOCAB)

    def test_summary_after_attach_smaller_tokenizer(self):
        m = make_model()
        m.attach_tokenizer_vocab(8)
        s = m.summary()
        self.assertEqual(s["tokenizer_vocab_size"], 8)
        self.assertEqual(s["model_vocab_size"], VOCAB)  # 10 != 8，两口径不一致
        self.assertEqual(s["vocab_size"], VOCAB)
        self.assertTrue(s["vocab_unified"])  # tokenizer <= model 视为已统一
        self.assertEqual(s["effective_vocab_size"], 8)

    def test_summary_after_attach_equal(self):
        m = make_model()
        m.attach_tokenizer_vocab(VOCAB)
        s = m.summary()
        self.assertEqual(s["tokenizer_vocab_size"], VOCAB)
        self.assertEqual(s["model_vocab_size"], VOCAB)
        self.assertEqual(s["effective_vocab_size"], VOCAB)
        self.assertTrue(s["vocab_unified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
