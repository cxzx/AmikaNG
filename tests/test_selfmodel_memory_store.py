"""长期记忆并入 NumPy 主核：HashingEmbedder / MemoryStore 主核导出与 NumPy 向量检索测试。"""
import tempfile
import unittest
from pathlib import Path

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import HashingEmbedder, MemoryStore, memory_store, utcnow
from amika_ng.selfmodel.memory_store import HashingEmbedder as CoreEmbedder
from amika_ng.selfmodel.memory_store import MemoryStore as CoreStore


class SelfModelMemoryStoreTests(unittest.TestCase):
    def test_core_exports_and_old_package_removed(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec("amika_ng.memory"))
        self.assertIs(memory_store.MemoryStore, CoreStore)
        self.assertIs(MemoryStore, CoreStore)
        self.assertIs(HashingEmbedder, CoreEmbedder)
        self.assertTrue(callable(utcnow))
        self.assertTrue(utcnow().endswith("+00:00"))

    def test_numpy_hash_embedder_vector_and_batch(self):
        emb = HashingEmbedder(64)
        vec = emb.embed_array("文化与旅游 Culture & Туризм")
        self.assertIsInstance(vec, np.ndarray)
        self.assertEqual(vec.shape, (64,))
        self.assertEqual(vec.dtype, np.float32)
        self.assertAlmostEqual(float(np.linalg.norm(vec)), 1.0, places=5)
        self.assertEqual(len(emb.embed("文化与旅游 Culture & Туризм")), 64)

        batch = emb.embed_batch(["论文选题", "ВНЖ", "keep_alive=5"])
        self.assertEqual(batch.shape, (3, 64))
        self.assertEqual(batch.dtype, np.float32)
        np.testing.assert_allclose(batch[0], emb.embed_array("论文选题"), atol=1e-6)
        self.assertEqual(emb.embed_batch([]).shape, (0, 64))

    def test_blob_roundtrip_and_cosine(self):
        emb = HashingEmbedder(96)
        blob = emb.to_blob("长期记忆")
        self.assertEqual(len(blob), 96 * 4)
        restored = HashingEmbedder.blob_to_array(blob)
        self.assertEqual(restored.shape, (96,))
        np.testing.assert_allclose(restored, emb.embed_array("长期记忆"), atol=1e-6)
        self.assertEqual(HashingEmbedder.blob_to_vec(b""), [])
        self.assertEqual(HashingEmbedder.blob_to_array(b"\x00\x01").size, 0)
        # 非 4 字节对齐的旧数据按完整 float 截断，不抛异常
        self.assertEqual(len(HashingEmbedder.blob_to_vec(blob[:-1])), 95)
        self.assertAlmostEqual(emb.cosine(restored, restored), 1.0, places=5)
        self.assertEqual(emb.cosine([], restored), 0.0)
        self.assertEqual(emb.cosine(None, restored), 0.0)

    def test_vector_scores_batch(self):
        emb = HashingEmbedder(32)
        rows = emb.embed_batch(["北京天气", "Москва ВНЖ", "python numpy"])
        q = emb.embed_array("numpy python")
        scores = emb.vector_scores(q, rows)
        self.assertEqual(scores.shape, (3,))
        self.assertEqual(int(np.argmax(scores)), 2)
        self.assertEqual(emb.vector_scores(q, np.zeros((0, 32), dtype=np.float32)).shape, (0,))

    def test_store_persists_numpy_embeddings_and_recalls(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mem.db"
            with MemoryStore(db, HashingEmbedder(128)) as store:
                id_cn = store.add_memory("论文选题：文化与艺术在旅游中的作用", title="ВКР", tags=["论文", "旅游"])
                id_ru = store.add_memory("Мне нужно продлить ВНЖ и записаться в ФНС", title="ВНЖ")
                blob = store._conn.execute("SELECT embedding FROM memories WHERE id=?", (id_cn,)).fetchone()[0]
                self.assertEqual(len(blob), 128 * 4)
                hits = store.search("旅游的作用", k=5)
                self.assertTrue(hits)
                self.assertEqual(hits[0]["id"], id_cn)
                self.assertGreater(hits[0]["vector_score"], 0.0)
                self.assertEqual(store.search("продлить ВНЖ", k=5)[0]["id"], id_ru)
            with MemoryStore(db, HashingEmbedder(128)) as reopened:
                self.assertEqual(reopened.get_memory(id_cn)["title"], "ВКР")
                self.assertEqual(reopened.search("旅游", k=5)[0]["id"], id_cn)

    def test_selfmodel_status_reports_long_term_memory(self):
        from amika_ng.selfmodel_toolbox_cli import _action_status
        import argparse
        import io
        import json
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = _action_status(argparse.Namespace(json=True))
        self.assertEqual(rc, 0)
        status = json.loads(buf.getvalue())
        self.assertIn("long_term_memory", status["capabilities"])
        import re as _re
        _m = _re.search(r"all (\d+) selfmodel modules", status["capabilities"]["core_modules"])
        self.assertIsNotNone(_m)
        self.assertGreaterEqual(int(_m.group(1)), 60)


if __name__ == "__main__":
    unittest.main()