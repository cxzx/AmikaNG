"""clean-room 自研测试：SiTU-GLU（Kimi K3 §2.3.2 思想）与 Attention Residuals（§2.2 思想）。

覆盖：公式/有界性、输入与参数数值梯度、TransformerBlock 切换、DepthAttention 多来源反向、
TransformerLM AttnRes 全链路参数数值梯度、小训练步 loss 下降、默认路径不回归、检查点往返。
"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import nn
from amika_ng.selfmodel.hybrid import NumpyBackend
from amika_ng.selfmodel.nn import DepthAttention, SiTUGLU, TransformerBlock, TransformerLM
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads, numerical_grad


class SiTUGLUTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(101)

    def test_formula_and_bounds(self):
        layer = SiTUGLU(6, 10, self.rng, beta1=4.0, beta2=25.0)
        x = self.rng.normal(size=(2, 3, 6))
        y = layer.forward(x)
        x2 = x.reshape(-1, 6)
        gate = 4.0 * np.tanh((x2 @ layer.Wg.data) / 4.0)
        up = 25.0 * np.tanh((x2 @ layer.Wu.data) / 25.0)
        h = gate * up
        ref = (h @ layer.Wd.data).reshape(y.shape)
        self.assertTrue(np.allclose(y, ref, atol=1e-12))
        # 两支路显式有界；极端正激活时不再线性增长（对比 SwiGLU 无界）
        big = np.full((1, 4, 6), 50.0)
        layer.forward(big)
        _, _, g, u, gate_b, up_b, h_b = layer._cache
        self.assertTrue(np.all(np.abs(g) <= 1.0) and np.all(np.abs(u) <= 1.0))
        self.assertTrue(np.all(np.abs(gate_b) <= 4.0 + 1e-12) and np.all(np.abs(up_b) <= 25.0 + 1e-12))
        self.assertTrue(np.all(np.abs(h_b) <= 100.0 + 1e-9))

    def test_gradients(self):
        layer = SiTUGLU(6, 10, self.rng)
        x = self.rng.normal(size=(2, 3, 6))
        up = self.rng.normal(size=(2, 3, 6))
        check_input_grad(self, layer, x, up, atol=1e-5)
        check_param_grads(self, layer, x, up, atol=1e-5)

    def test_block_switch_and_validation(self):
        blk = TransformerBlock(8, 2, 16, self.rng, ffn_type="situglu")
        self.assertIsInstance(blk.ffn, SiTUGLU)
        x = self.rng.normal(size=(2, 4, 8))
        up = self.rng.normal(size=(2, 4, 8))
        check_input_grad(self, blk, x, up, atol=1e-5)
        check_param_grads(self, blk, x, up, atol=1e-5)
        with self.assertRaises(ValueError):
            TransformerBlock(8, 2, 16, self.rng, ffn_type="nope")
        with self.assertRaises(ValueError):
            SiTUGLU(4, 8, self.rng, beta1=0.0)


class DepthAttentionTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(202)

    def test_weights_are_convex_combination(self):
        da = DepthAttention(5, self.rng)
        src = [self.rng.normal(size=(2, 3, 5)) * (10.0 ** k) for k in (0, 1, 2)]
        out = da.forward(src)
        V = np.stack(src, axis=2)
        self.assertLessEqual(np.max(np.abs(out)), np.max(np.abs(V)) + 1e-12)
        V_, R, inv, A = da._cache
        self.assertTrue(np.allclose(A.sum(axis=-1), 1.0, atol=1e-12))
        self.assertTrue(np.all(A >= 0.0))

    def test_gradients_multi_source(self):
        da = DepthAttention(4, self.rng)
        src = [self.rng.normal(size=(2, 3, 4)) for _ in range(3)]
        up = self.rng.normal(size=(2, 3, 4))
        da.zero_grad()
        da.forward(src)
        dlist = da.backward(up)
        self.assertEqual(len(dlist), 3)

        def f(vals):
            return float(np.sum(da.forward(vals) * up))

        for k, s in enumerate(src):
            def fk(flat, k=k):
                vals = [v.copy() for v in src]
                vals[k] = flat.reshape(s.shape)
                return f(vals)
            num = numerical_grad(fk, s.ravel()).reshape(s.shape)
            self.assertTrue(np.allclose(dlist[k], num, atol=1e-5, rtol=1e-4),
                            f"source {k} max diff={np.max(np.abs(dlist[k] - num))}")
        orig = da.w.data.copy()
        ana = da.w.grad.copy()

        def fw(flat):
            da.w.data[...] = flat.reshape(orig.shape)
            return f(src)

        num = numerical_grad(fw, orig.ravel()).reshape(orig.shape)
        da.w.data[...] = orig
        self.assertTrue(np.allclose(ana, num, atol=1e-5, rtol=1e-4),
                        f"w max diff={np.max(np.abs(ana - num))}")


class AttnResLMTests(unittest.TestCase):
    def _small(self, **kw):
        cfg = dict(vocab_size=10, d_model=8, num_layers=2, num_heads=2, ffn_dim=16,
                   max_seq=8, dropout=0.0, rng=np.random.default_rng(303))
        cfg.update(kw)
        return TransformerLM(**cfg)

    def test_param_gradients_full_path(self):
        model = self._small(residual_mode="attnres")
        self.assertEqual(len(model.depth_attn), 2)
        idx = np.array([[1, 2, 3, 4], [2, 5, 1, 7]], dtype=np.int64)
        up = np.random.default_rng(304).normal(size=(2, 4, 10))

        def fwd():
            return float(np.sum(model.forward(idx) * up))

        model.zero_grad()
        model.forward(idx)
        model.backward(up)
        names = ["0.W", "3.w", "4.w", "5.w", "6.gamma",
                 "1.3.Wg", "1.3.Wu", "1.3.Wd", "2.1.Wq", "2.2.gamma"]
        params = dict(model.parameters())
        for name in names:
            self.assertIn(name, params)
            p = params[name]
            orig = p.data.copy()
            ana = p.grad.copy()

            def f(flat, p=p):
                p.data[...] = flat.reshape(orig.shape)
                return fwd()

            num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
            p.data[...] = orig
            self.assertTrue(np.allclose(ana, num, atol=2e-5, rtol=1e-4),
                            f"{name} max diff={np.max(np.abs(ana - num))}")

    def test_attnres_situglu_training_step_reduces_loss(self):
        model = self._small(residual_mode="attnres", ffn_type="situglu")
        opt = nn.AdamW(model, lr=0.05, weight_decay=0.0)
        idx = np.array([[1, 2, 3, 4], [5, 6, 7, 8]], dtype=np.int64)
        tgt = np.array([[2, 3, 4, 5], [6, 7, 8, 1]], dtype=np.int64)
        losses = []
        for _ in range(8):
            opt.zero_grad()
            logits = model.forward(idx)
            loss, dlogits = nn.softmax_cross_entropy(logits, tgt)
            model.backward(dlogits)
            opt.step()
            losses.append(loss)
        self.assertLess(losses[-1], losses[0])

    def test_default_path_unchanged_and_no_depth_params(self):
        std = self._small()
        self.assertEqual(std.residual_mode, "standard")
        self.assertEqual(std.depth_attn, [])
        keys = [k for k, _ in std.parameters()]
        self.assertFalse(any("depth" in k for k in keys))
        # 默认 SwiGLU 块与旧版相同：ffn 是 SwiGLU
        self.assertIsInstance(std.blocks[0].ffn, nn.SwiGLU)
        idx = np.array([[1, 2, 3, 4, 1]], dtype=np.int64)
        logits = std.forward(idx)
        self.assertEqual(logits.shape, (1, 5, 10))
        n_std = sum(p.data.size for _, p in std.parameters())
        n_ar = sum(p.data.size for _, p in self._small(residual_mode="attnres").parameters())
        # AttnRes 只多出 (L+1)*d 个伪查询参数
        self.assertEqual(n_ar - n_std, 3 * 8)

    def test_reject_unknown_residual_mode(self):
        with self.assertRaises(ValueError):
            self._small(residual_mode="bogus")

    def test_hybrid_backend_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            backend = NumpyBackend(vocab_size=10, d_model=8, num_layers=2, num_heads=2,
                                   ffn_dim=16, max_seq=8, seed=11,
                                   ffn_type="situglu", residual_mode="attnres")
            path = backend.save(td + "/ckpt.npz")
            loaded = NumpyBackend.from_checkpoint(path)
            self.assertEqual(loaded.config["ffn_type"], "situglu")
            self.assertEqual(loaded.config["residual_mode"], "attnres")
            idx = np.array([[1, 2, 3]], dtype=np.int64)
            self.assertTrue(np.allclose(backend.model.forward(idx), loaded.model.forward(idx)))


if __name__ == "__main__":
    unittest.main()