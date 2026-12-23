"""多模态训练 / 评估 / 生成统一封装测试。"""
import sys
import tempfile
import unittest
from pathlib import Path

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel.multimodal_core import MultimodalTransformerLM
from amika_ng.selfmodel.multimodal_training import (
    evaluate_multimodal, generate_multimodal, train_multimodal,
)


def _small_mm(seed=0):
    return MultimodalTransformerLM(
        vocab_size=6, d_model=4, num_layers=1, num_heads=2, ffn_dim=8,
        max_seq=8, max_image_tokens=4, max_audio_tokens=4,
        image_channels=1, audio_channels=1, dropout=0.0,
        tie_weights=True, rng=np.random.default_rng(seed),
    )


class MultimodalTrainingTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(21)
        self.batches = [
            {
                "text_ids": np.array([[0, 2], [1, 3]]),
                "targets": np.array([[2, 4], [3, 5]]),
                "image": self.rng.normal(size=(2, 3, 3, 1)),
                "audio": self.rng.normal(size=(2, 5, 1)),
            },
            {
                "text_ids": np.array([[2, 4], [0, 5]]),
                "targets": np.array([[4, 1], [5, 2]]),
                "image": self.rng.normal(size=(2, 3, 3, 1)),
            },
        ]

    def test_train_multimodal_loss_decreases(self):
        model = _small_mm(1)
        history = train_multimodal(model, self.batches, steps=25, lr=5e-2,
                                   weight_decay=0.0, grad_clip=5.0)
        self.assertEqual(len(history["losses"]), 25)
        self.assertLess(history["last_loss"], history["first_loss"] * 0.85)

    def test_evaluate_multimodal_metrics_and_mode_restore(self):
        model = _small_mm(2)
        model.train(True)
        metrics = evaluate_multimodal(model, self.batches)
        self.assertEqual(metrics["batches"], 2)
        self.assertEqual(metrics["tokens"], 8)
        self.assertGreaterEqual(metrics["loss"], 0.0)
        self.assertGreaterEqual(metrics["token_accuracy"], 0.0)
        self.assertLessEqual(metrics["token_accuracy"], 1.0)
        self.assertTrue(model.training)
        self.assertEqual(metrics["loss"], metrics["loss"])

    def test_generate_multimodal_wrapper(self):
        model = _small_mm(3)
        model.eval()
        prompt = np.array([[0, 2]])
        image = self.rng.normal(size=(1, 3, 3, 1))
        audio = self.rng.normal(size=(1, 5, 1))
        out = generate_multimodal(model, prompt, image=image, audio=audio,
                                  max_new_tokens=3, temperature=0.0)
        self.assertEqual(out.shape, (1, 5))
        self.assertTrue(np.all(out[0, :2] == prompt[0]))

    def test_invalid_batches_rejected(self):
        model = _small_mm(4)
        with self.assertRaises(ValueError):
            train_multimodal(model, [])
        with self.assertRaises(ValueError):
            train_multimodal(model, [{"text_ids": np.array([[0]])}])
        with self.assertRaises(ValueError):
            evaluate_multimodal(model, [])
        with self.assertRaises(ValueError):
            train_multimodal(model, [{"text_ids": np.array([[0]]),
                                      "targets": np.array([[1]])}], steps=0)


    def test_joint_scale_script_smoke_preset_and_checkpoint(self):
        root = Path(__file__).resolve().parents[1]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from experiments.train_multimodal_joint import build_batches, run
        batches = build_batches(6, 3, image_size=8, audio_frames=16)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0]["image"].shape, (3, 8, 8, 3))
        with tempfile.TemporaryDirectory() as td:
            meta = run("smoke", steps=2, out_dir=td, seed=0)
            self.assertTrue(meta["checkpoint_reload_ok"])
            self.assertEqual(meta["preset"], "smoke")
            self.assertTrue((Path(td) / "model.npz").is_file())
            self.assertTrue((Path(td) / "metrics.json").is_file())
            self.assertLessEqual(meta["last_loss"], meta["first_loss"] * 1.5)


if __name__ == "__main__":
    unittest.main()
