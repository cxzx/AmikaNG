"""多模态主核心测试：图像/音频编码器、统一 token 反向、条件生成与检查点。"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import nn
from amika_ng.selfmodel.multimodal_core import (
    AudioEncoder, MultimodalTransformerLM, VisionEncoder,
    load_multimodal_checkpoint, save_multimodal_checkpoint,
)
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads, numerical_grad


def _small_mm(seed=0):
    return MultimodalTransformerLM(
        vocab_size=6, d_model=2, num_layers=1, num_heads=2, ffn_dim=4,
        max_seq=8, max_image_tokens=4, max_audio_tokens=4,
        image_channels=1, audio_channels=1, dropout=0.0,
        tie_weights=True, rng=np.random.default_rng(seed),
    )


class MultimodalEncoderTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(41)

    def test_vision_encoder_grad(self):
        enc = VisionEncoder(1, 2, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 1))
        up = self.rng.normal(size=(1, 1, 2))
        check_input_grad(self, enc, x, up, atol=1e-4)
        check_param_grads(self, enc, x, up, atol=1e-4)

    def test_audio_encoder_grad(self):
        enc = AudioEncoder(1, 2, rng=self.rng)
        x = self.rng.normal(size=(1, 5, 1))
        up = self.rng.normal(size=(1, 2, 2))
        check_input_grad(self, enc, x, up, atol=1e-4)
        check_param_grads(self, enc, x, up, atol=1e-4)


class MultimodalModelTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(43)
        self.model = _small_mm(1)
        self.model.eval()
        self.text = np.array([[0, 2]])
        self.image = self.rng.normal(size=(1, 3, 3, 1))
        self.audio = self.rng.normal(size=(1, 3, 1))

    def test_all_modalities_forward_shapes_and_layout(self):
        model = _small_mm(2)
        model.eval()
        logits = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
        # 图像 1 token + 音频 1 token + 文本 2 token = 4
        self.assertEqual(logits.shape, (1, 4, 6))
        self.assertEqual(model.text_slice(), slice(2, 4))
        self.assertEqual(model.text_logits(logits).shape, (1, 2, 6))
        # 纯文本、纯图像、纯音频都可单独前向
        self.assertEqual(model.forward(text_ids=self.text).shape, (1, 2, 6))
        self.assertEqual(model.forward(image=self.image).shape, (1, 1,6))
        self.assertEqual(model.forward(audio=self.audio).shape, (1, 1, 6))

    def test_multimodal_full_parameter_grads(self):
        model = _small_mm(3)
        model.eval()
        up = self.rng.normal(size=(1, 4, 6))
        model.zero_grad()
        logits = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
        model.backward(up)
        self.assertEqual(logits.shape, up.shape)
        params = dict(model.parameters())
        for name, p in params.items():
            analytic = p.grad.copy()
            orig = p.data.copy()

            def loss(flat):
                p.data[...] = flat.reshape(orig.shape)
                out = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
                return float(np.sum(out * up))

            num = numerical_grad(loss, orig.ravel()).reshape(orig.shape)
            p.data[...] = orig
            self.assertTrue(np.allclose(analytic, num, atol=1e-4, rtol=1e-4),
                            f"{name} max diff={np.max(np.abs(analytic - num))}")

    def test_image_changes_text_logits(self):
        model = _small_mm(4)
        model.eval()
        l_text_only = model.forward(text_ids=self.text)
        l_cond1 = model.forward(text_ids=self.text, image=self.image)
        l_cond2 = model.forward(text_ids=self.text, image=self.image * 2.0 + 1.0)
        self.assertEqual(l_text_only.shape, (1, 2, 6))
        self.assertFalse(np.allclose(l_cond1[:, -2:, :], l_cond2[:, -2:, :]))

    def test_text_loss_only_text_positions(self):
        model = _small_mm(5)
        model.eval()
        logits = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
        targets = np.array([[1, 3]])
        loss, dlogits = model.text_loss(logits, targets)
        ref_loss, ref_d = nn.softmax_cross_entropy(model.text_logits(logits), targets)
        self.assertAlmostEqual(loss, ref_loss, places=10)
        self.assertTrue(np.allclose(dlogits[:, model.text_slice(), :], ref_d))
        self.assertTrue(np.allclose(dlogits[:, :2, :], 0.0))

    def test_conditional_generate_text(self):
        model = _small_mm(6)
        model.eval()
        out = model.generate_text(np.array([[0, 2]]), image=self.image, audio=self.audio,
                                  max_new_tokens=3, temperature=0.0)
        self.assertEqual(out.shape, (1, 5))
        self.assertTrue(np.all(out[0, :2] == self.text[0]))
        self.assertTrue(np.all((out >= 0) & (out < 6)))
        out1d = model.generate_text(np.array([0, 2]), image=self.image, max_new_tokens=2,
                                    temperature=0.7, top_k=3, rng=self.rng)
        self.assertEqual(out1d.shape, (4,))
        self.assertTrue(np.all(out1d[:2] == np.array([0, 2])))

    def test_multimodal_training_loss_decreases(self):
        model = _small_mm(7)
        opt = nn.AdamW(model, lr=5e-2, weight_decay=0.0)
        targets = np.array([[1, 3]])
        first = None
        last = None
        for _ in range(20):
            opt.zero_grad()
            logits = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
            loss, dlogits = model.text_loss(logits, targets)
            model.backward(dlogits)
            nn.clip_grad_norm([p for _, p in model.parameters()], 5.0)
            opt.step()
            if first is None:
                first = loss
            last = loss
        self.assertLess(last, first * 0.8)

    def test_multimodal_checkpoint_roundtrip(self):
        model = _small_mm(8)
        model.eval()
        logits_before = model.forward(text_ids=self.text, image=self.image, audio=self.audio)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/mm.npz"
            save_multimodal_checkpoint(path, model, {"note": "多模态检查点"})
            restored, meta = load_multimodal_checkpoint(path)
            self.assertEqual(meta.get("note"), "多模态检查点")
            self.assertEqual(restored.config_dict()["d_model"], 2)
            restored.eval()
            logits_after = restored.forward(text_ids=self.text, image=self.image, audio=self.audio)
            self.assertTrue(np.allclose(logits_before, logits_after))

    def test_batch_mismatch_rejected(self):
        model = _small_mm(9)
        with self.assertRaises(ValueError):
            model.forward(text_ids=np.array([[0, 1], [2, 3]]), image=self.image)


if __name__ == "__main__":
    unittest.main()