"""视觉分类训练封装测试：训练、评估、检查点与非法输入。"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel.vision_backbone import VisionClassifierND
from amika_ng.selfmodel.vision_training import (
    evaluate_vision_classifier, load_vision_classifier_checkpoint,
    save_vision_classifier_checkpoint, train_vision_classifier,
)


class VisionTrainingTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(51)
        x0 = self.rng.normal(0.0, 0.15, size=(2, 6, 6, 1))
        x1 = self.rng.normal(1.0, 0.15, size=(2, 6, 6, 1))
        self.batches = [{"x": np.concatenate([x0, x1], axis=0),
                         "labels": np.array([0, 0, 1, 1], dtype=np.int64)}]

    def _classifier(self, seed=1):
        return VisionClassifierND(
            in_channels=1, num_classes=2, channels=(4, 4), ndim=2,
            block="residual", blocks_per_stage=1, kernel_size=3,
            norm="group", activation="relu", rng=np.random.default_rng(seed))

    def test_train_vision_classifier_loss_decreases(self):
        model = self._classifier(1)
        before = evaluate_vision_classifier(model, self.batches)
        history = train_vision_classifier(model, self.batches, steps=20,
                                          lr=5e-2, weight_decay=0.0, grad_clip=5.0)
        after = evaluate_vision_classifier(model, self.batches)
        self.assertEqual(len(history["losses"]), 20)
        self.assertLess(history["last_loss"], history["first_loss"] * 0.85)
        self.assertLessEqual(after["loss"], before["loss"])
        self.assertGreaterEqual(after["accuracy"], 0.5)

    def test_evaluate_metrics_and_mode_restore(self):
        model = self._classifier(2)
        model.train(True)
        metrics = evaluate_vision_classifier(model, self.batches)
        self.assertEqual(metrics["samples"], 4)
        self.assertEqual(metrics["batches"], 1)
        self.assertGreaterEqual(metrics["loss"], 0.0)
        self.assertGreaterEqual(metrics["accuracy"], 0.0)
        self.assertLessEqual(metrics["accuracy"], 1.0)
        self.assertTrue(model.training)

    def test_checkpoint_roundtrip_predict(self):
        model = self._classifier(3)
        x = self.batches[0]["x"]
        pred_before = model.predict(x)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/vision.npz"
            save_vision_classifier_checkpoint(path, model, {"note": "视觉检查点"})
            restored, meta = load_vision_classifier_checkpoint(path)
            self.assertEqual(meta.get("note"), "视觉检查点")
            cfg = restored.config_dict()
            self.assertEqual(cfg["ndim"], 2)
            self.assertEqual(cfg["num_classes"], 2)
            self.assertEqual(cfg["channels"], [4, 4])
            pred_after = restored.predict(x)
            self.assertTrue(np.array_equal(pred_before, pred_after))

    def test_3d_classifier_training_and_checkpoint_smoke(self):
        model = VisionClassifierND(
            in_channels=1, num_classes=3, channels=(4,), ndim=3,
            block="residual", blocks_per_stage=1, kernel_size=3,
            norm="group", activation="relu", rng=np.random.default_rng(4))
        x = self.rng.normal(size=(2, 4, 4, 4, 1))
        labels = np.array([0, 2], dtype=np.int64)
        history = train_vision_classifier(model, [{"x": x, "labels": labels}],
                                          steps=3, lr=1e-2)
        self.assertEqual(len(history["losses"]), 3)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/vision3d.npz"
            save_vision_classifier_checkpoint(path, model)
            restored, meta = load_vision_classifier_checkpoint(path)
            self.assertEqual(restored.ndim, 3)
            self.assertEqual(meta["format"], "amika-vision-classifier-v1")

    def test_invalid_batches_and_checkpoint_rejected(self):
        model = self._classifier(5)
        with self.assertRaises(ValueError):
            train_vision_classifier(model, [])
        with self.assertRaises(ValueError):
            train_vision_classifier(model, [{"x": self.batches[0]["x"]}])
        with self.assertRaises(ValueError):
            train_vision_classifier(model, [{"x": self.batches[0]["x"],
                                             "labels": np.array([0, 1, 2, 1])}])
        with self.assertRaises(ValueError):
            evaluate_vision_classifier(model, [])
        with tempfile.TemporaryDirectory() as td:
            path = td + "/bad.npz"
            from amika_ng.selfmodel import nn
            nn.save_checkpoint(path, model, metadata={"format": "x"})
            with self.assertRaises(ValueError):
                load_vision_classifier_checkpoint(path)


if __name__ == "__main__":
    unittest.main()