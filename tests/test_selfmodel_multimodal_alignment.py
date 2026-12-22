"""多模态对比对齐测试：数值梯度、掩码池化、训练、检索与检查点。"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import nn
from amika_ng.selfmodel.multimodal_alignment import (
    AudioTextAligner, ContrastiveAligner, ImageTextAligner, TextEncoderForAlignment,
    load_aligner_checkpoint, save_aligner_checkpoint, train_contrastive_aligner,
)
from test_selfmodel_nn_toolbox import numerical_grad


def _check_param_grads(tc, model, forward_fn, atol=1e-4):
    model.zero_grad()
    loss = forward_fn()
    tc.assertIsInstance(loss, float)
    model.backward(1.0)
    for name, p in model.parameters():
        analytic = p.grad.copy()
        orig = p.data.copy()

        def f(flat, _p=p, _orig=orig):
            _p.data[...] = flat.reshape(_orig.shape)
            return float(forward_fn())

        num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
        p.data[...] = orig
        tc.assertTrue(np.allclose(analytic, num, atol=atol, rtol=1e-4),
                      f"{name} shape={orig.shape} max diff={np.max(np.abs(analytic - num))}")


class AlignerTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(123)
        self.text = np.array([[0, 1], [2, 3]], dtype=np.int64)
        self.mask = np.array([[1.0, 1.0], [1.0, 0.0]])
        self.image = self.rng.normal(size=(2, 3, 3, 1))
        self.audio = self.rng.normal(size=(2, 5, 1))

    def test_image_text_all_parameter_grads_with_mask(self):
        model = ImageTextAligner(vocab_size=4, d_model=2, num_layers=1, num_heads=2,
                                 ffn_dim=4, max_seq=4, image_channels=1, embed_dim=2,
                                 init_temperature=0.5, rng=np.random.default_rng(1))
        _check_param_grads(
            self, model,
            lambda: model.forward(self.text, image=self.image, text_mask=self.mask))

    def test_audio_text_all_parameter_grads_with_mask(self):
        model = AudioTextAligner(vocab_size=4, d_model=2, num_layers=1, num_heads=2,
                                 ffn_dim=4, max_seq=4, audio_channels=1, embed_dim=2,
                                 init_temperature=0.5, rng=np.random.default_rng(2))
        _check_param_grads(
            self, model,
            lambda: model.forward(self.text, audio=self.audio, text_mask=self.mask))

    def test_text_encoder_mask_changes_output(self):
        enc = TextEncoderForAlignment(4, 2, num_layers=1, num_heads=2, ffn_dim=4,
                                      max_seq=4, rng=np.random.default_rng(3))
        h_full = enc.forward(self.text)
        h_mask = enc.forward(self.text, mask=self.mask)
        self.assertEqual(h_full.shape, (2, 2))
        self.assertEqual(h_mask.shape, (2, 2))
        self.assertTrue(np.allclose(h_full[0], h_mask[0]))
        self.assertFalse(np.allclose(h_full[1], h_mask[1]))

    def test_similarity_and_retrieval(self):
        model = ImageTextAligner(vocab_size=4, d_model=4, num_layers=1, num_heads=2,
                                 ffn_dim=8, max_seq=4, image_channels=1, embed_dim=4,
                                 rng=np.random.default_rng(4))
        zt = model.encode_text(self.text)
        zi = model.encode_image(self.image)
        self.assertEqual(zt.shape, (2, 4))
        self.assertEqual(zi.shape, (2, 4))
        self.assertTrue(np.allclose(np.linalg.norm(zt, axis=1), 1.0, atol=1e-10))
        self.assertTrue(np.allclose(np.linalg.norm(zi, axis=1), 1.0, atol=1e-10))
        sim = model.similarity(self.text, image=self.image)
        self.assertTrue(np.allclose(sim, zi @ zt.T, atol=1e-12))
        idx = model.retrieval_indices(self.text, image=self.image)
        self.assertEqual(idx.shape, (2, 2))

    def test_contrastive_training_loss_decreases(self):
        model = ImageTextAligner(vocab_size=4, d_model=4, num_layers=1, num_heads=2,
                                 ffn_dim=8, max_seq=4, image_channels=1, embed_dim=4,
                                 init_temperature=0.2, rng=np.random.default_rng(5))
        batches = [{"text_ids": self.text, "image": self.image, "text_mask": self.mask}]
        history = train_contrastive_aligner(model, batches, steps=20, lr=5e-2,
                                            weight_decay=0.0, grad_clip=5.0)
        self.assertEqual(len(history["losses"]), 20)
        self.assertLess(history["last_loss"], history["first_loss"] * 0.8)

    def test_aligner_checkpoint_roundtrip(self):
        model = ImageTextAligner(vocab_size=4, d_model=2, num_layers=1, num_heads=2,
                                 ffn_dim=4, max_seq=4, image_channels=1, embed_dim=2,
                                 init_temperature=0.25, rng=np.random.default_rng(6))
        before = model.similarity(self.text, image=self.image)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/aligner.npz"
            save_aligner_checkpoint(path, model, {"note": "对齐检查点"})
            restored, meta = load_aligner_checkpoint(path)
            self.assertEqual(meta.get("note"), "对齐检查点")
            self.assertEqual(restored.config_dict()["modality"], "image")
            after = restored.similarity(self.text, image=self.image)
            self.assertTrue(np.allclose(before, after, atol=1e-12))

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            ContrastiveAligner(modality="video", vocab_size=4, d_model=2)
        with self.assertRaises(ValueError):
            ImageTextAligner(vocab_size=4, d_model=2, init_temperature=0.0)
        model = ImageTextAligner(vocab_size=4, d_model=2, num_layers=1, num_heads=2,
                                 ffn_dim=4, max_seq=4, image_channels=1, embed_dim=2,
                                 rng=np.random.default_rng(7))
        with self.assertRaises(ValueError):
            model.forward(self.text, text_mask=np.zeros((2, 2)))
        with self.assertRaises(ValueError):
            model.forward(self.text)  # 缺少 image
        with self.assertRaises(ValueError):
            model.similarity(self.text, audio=self.audio)  # 模态不匹配


if __name__ == "__main__":
    unittest.main()