"""P1 本机推理、multimodal_bridge 与成长账本自动回填测试。"""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import amika_ng  # noqa: F401
from amika_ng.selfmodel.growth import growth_record_from_meta, GrowthLedger
from amika_ng.selfmodel.multimodal_bridge import MultimodalBridge
from amika_ng.selfmodel.multimodal_training import evaluate_multimodal
from amika_ng.selfmodel.p1_runtime import P1RuntimeLM


def _tiny_p1(vocab=12, d_model=8, layers=1, heads=2, ff=16, max_seq=16):
    rng = np.random.default_rng(7)
    p = {"emb.weight": rng.normal(0, 0.02, (vocab, d_model)),
         "pos.weight": rng.normal(0, 0.02, (max_seq, d_model)),
         "ln_f.weight": np.ones(d_model), "ln_f.bias": np.zeros(d_model),
         "head.weight": rng.normal(0, 0.02, (vocab, d_model))}
    for i in range(layers):
        pre = f"blocks.{i}."
        p[pre + "ln1.weight"] = np.ones(d_model); p[pre + "ln1.bias"] = np.zeros(d_model)
        p[pre + "qkv.weight"] = rng.normal(0, 0.02, (3 * d_model, d_model))
        p[pre + "proj.weight"] = rng.normal(0, 0.02, (d_model, d_model))
        p[pre + "ln2.weight"] = np.ones(d_model); p[pre + "ln2.bias"] = np.zeros(d_model)
        p[pre + "ff1.weight"] = rng.normal(0, 0.02, (ff, d_model)); p[pre + "ff1.bias"] = np.zeros(ff)
        p[pre + "ff2.weight"] = rng.normal(0, 0.02, (d_model, ff)); p[pre + "ff2.bias"] = np.zeros(d_model)
    cfg = {"config": {"vocab": vocab, "d_model": d_model, "n_layers": layers,
                      "n_heads": heads, "d_ff": ff, "max_seq": max_seq}}
    return P1RuntimeLM(cfg, p), p, cfg


class P1RuntimeTests(unittest.TestCase):
    def test_forward_shape_and_generate(self):
        model, _, _ = _tiny_p1()
        ids = np.array([[1, 2, 3, 4]], dtype=np.int64)
        logits = model.forward(ids)
        self.assertEqual(logits.shape, (1, 4, 12))
        self.assertTrue(np.all(np.isfinite(logits)))
        res = model.generate(ids[0], max_new_tokens=3, temperature=0.0, stop_ids=[99])
        self.assertEqual(res["completion_tokens"], 3)
        self.assertEqual(res["ids"].shape, (1, 7))

    def test_tokenizer_vocab_unification_and_id_bounds(self):
        model, _, _ = _tiny_p1(vocab=12)
        self.assertEqual(model.attach_tokenizer_vocab(8), 8)
        s = model.summary()
        self.assertEqual(s["model_vocab_size"], 12)
        self.assertEqual(s["tokenizer_vocab_size"], 8)
        self.assertEqual(s["effective_vocab_size"], 8)
        self.assertTrue(s["vocab_unified"])
        with self.assertRaises(ValueError):
            model.attach_tokenizer_vocab(13)
        with self.assertRaises(ValueError):
            model.forward(np.array([[12]], dtype=np.int64))
        with self.assertRaises(ValueError):
            model.forward(np.array([[-1]], dtype=np.int64))

    def test_save_npz_and_load_with_sidecar(self):
        _, p, cfg = _tiny_p1()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "model.npz"
            np.savez(path, **p)
            (Path(td) / "best.meta.json").write_text(json.dumps(cfg), encoding="utf-8")
            loaded = P1RuntimeLM.load(path)
            self.assertEqual(loaded.n_layers, 1)
            self.assertEqual(loaded.vocab_size, 12)
            logits = loaded.forward(np.array([[1, 2]]))
            self.assertEqual(logits.shape, (1, 2, 12))


class MultimodalBridgeTests(unittest.TestCase):
    def _batches(self):
        rng = np.random.default_rng(3)
        return [{"text_ids": rng.integers(0, 12, size=(2, 4)),
                 "targets": rng.integers(0, 12, size=(2, 4)),
                 "image": rng.normal(size=(2, 8, 8, 3)).astype(np.float32),
                 "audio": rng.normal(size=(2, 6, 1)).astype(np.float32)}]

    def test_train_evaluate_save_load_generate(self):
        bridge = MultimodalBridge.from_config(
            {"vocab_size": 12, "d_model": 8, "num_layers": 1, "num_heads": 2,
             "ffn_dim": 16, "max_seq": 48, "max_image_tokens": 8,
             "max_audio_tokens": 8, "image_channels": 3, "audio_channels": 1,
             "tie_weights": True, "dropout": 0.0}, seed=1, image_size=(8, 8))
        hist = bridge.train(self._batches(), steps=3, lr=0.02)
        self.assertEqual(hist["steps"], 3)
        metrics = bridge.evaluate(self._batches())
        self.assertEqual(metrics["batches"], 1)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bridge.npz"
            bridge.save(path, metadata={"training_steps": 3})
            loaded = MultimodalBridge.from_checkpoint(path, image_size=(8, 8))
            out = loaded.generate(np.array([[1, 2]]),
                                  image=np.zeros((1, 8, 8, 3), dtype=np.float32),
                                  audio=np.zeros((1, 6, 1), dtype=np.float32),
                                  max_new_tokens=2, temperature=0.0)
            self.assertEqual(out.shape, (1, 4))
            self.assertEqual(loaded.status()["modalities"], ["text", "image", "audio"])


class GrowthBackfillTests(unittest.TestCase):
    def test_ingest_meta_records_metrics_without_fake_scores(self):
        with tempfile.TemporaryDirectory() as td:
            meta = Path(td) / "best.meta.json"
            meta.write_text(json.dumps({"step": 3000, "val_loss": 1.72,
                                        "gate_loss": 1.34, "config": {"vocab": 32000}}),
                            encoding="utf-8")
            out = growth_record_from_meta(meta, notes="v3", store_dir=Path(td) / "growth")
            rec = out["record"]
            self.assertIn("gate_loss", rec["metrics"])
            self.assertAlmostEqual(rec["metrics"]["gate_loss"], 1.34)
            self.assertNotIn("knowledge", rec["metrics"])
            self.assertFalse(rec["passed"])
            self.assertTrue((Path(td) / "growth" / "growth_ledger.json").is_file())
            st = GrowthLedger(Path(td) / "growth").status()
            self.assertEqual(len(st["history"]), 1)
            self.assertIn("v3", st["latest"]["notes"])


if __name__ == "__main__":
    unittest.main()
