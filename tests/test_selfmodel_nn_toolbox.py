"""Notype NumPy 主核心层框架梯度/行为测试（纯 unittest + pytest 均可运行）。"""
import math
import tempfile
import unittest

# 先导入 amika_ng 挂载工程私有运行时，再导入 numpy，避免进程内出现两份 numpy
# （私有运行时若在 numpy 已载入后替换 sys.modules，会产生两种 ndarray 类型）。
import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import nn


def numerical_grad(f, x, eps=1e-6):
    x = np.array(x, dtype=np.float64, copy=True)
    g = np.zeros_like(x)
    it = np.nditer(x, flags=["multi_index"])
    while not it.finished:
        idx = it.multi_index
        old = x[idx]
        x[idx] = old + eps
        fp = f(x)
        x[idx] = old - eps
        fm = f(x)
        g[idx] = (fp - fm) / (2 * eps)
        x[idx] = old
        it.iternext()
    return g


def check_input_grad(test, layer, x, upstream=None, atol=1e-5):
    x = np.asarray(x, dtype=np.float64)
    upstream = np.ones_like(layer.forward(x)) if upstream is None else upstream
    layer.zero_grad()
    y = layer.forward(x)
    dx = layer.backward(upstream)
    f = lambda z: float(np.sum(layer.forward(z) * upstream))
    num = numerical_grad(f, x)
    test.assertTrue(np.allclose(dx, num, atol=atol, rtol=1e-4), f"max diff={np.max(np.abs(dx - num))}")


def check_param_grads(test, layer, x, upstream=None, atol=1e-5):
    x = np.asarray(x, dtype=np.float64)
    upstream = np.ones_like(layer.forward(x)) if upstream is None else upstream
    layer.zero_grad()
    layer.forward(x)
    layer.backward(upstream)
    for name, p in layer.parameters():
        analytic = p.grad.copy()
        orig = p.data.copy()

        def f(flat):
            p.data[...] = flat.reshape(orig.shape)
            return float(np.sum(layer.forward(x) * upstream))

        num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
        p.data[...] = orig
        test.assertTrue(np.allclose(analytic, num, atol=atol, rtol=1e-4),
                        f"{type(layer).__name__}.{name} max diff={np.max(np.abs(analytic - num))}")


class ToolboxGradientTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(7)

    def test_linear_grad(self):
        layer = nn.Linear(4, 3, bias=True, rng=self.rng)
        x = self.rng.normal(size=(2, 4))
        up = self.rng.normal(size=(2, 3))
        check_input_grad(self, layer, x, up)
        check_param_grads(self, layer, x, up)

    def test_activation_grads(self):
        x = self.rng.normal(size=(2, 5))
        up = self.rng.normal(size=(2, 5))
        for layer in (nn.ReLU(), nn.GELU(), nn.Softmax()):
            check_input_grad(self, layer, x, up)

    def test_layernorm_grad(self):
        layer = nn.LayerNorm(4)
        layer.gamma.data[:] = self.rng.normal(1.0, 0.2, size=4)
        layer.beta.data[:] = self.rng.normal(0.0, 0.2, size=4)
        x = self.rng.normal(size=(2, 3, 4))
        up = self.rng.normal(size=(2, 3, 4))
        check_input_grad(self, layer, x, up)
        check_param_grads(self, layer, x, up)

    def test_rmsnorm_grad(self):
        layer = nn.RMSNorm(4)
        layer.gamma.data[:] = self.rng.normal(1.0, 0.2, size=4)
        x = self.rng.normal(size=(2, 3, 4))
        up = self.rng.normal(size=(2, 3, 4))
        check_input_grad(self, layer, x, up)
        check_param_grads(self, layer, x, up)

    def test_embedding_grad(self):
        layer = nn.Embedding(7, 3, rng=self.rng)
        idx = np.array([[0, 3, 3], [6, 1, 0]])
        up = self.rng.normal(size=(2, 3, 3))
        layer.zero_grad()
        layer.forward(idx)
        layer.backward(up)

        def f(flat):
            layer.W.data[...] = flat.reshape(layer.W.data.shape)
            return float(np.sum(layer.forward(idx) * up))

        orig = layer.W.data.copy()
        num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
        layer.W.data[...] = orig
        self.assertTrue(np.allclose(layer.W.grad, num, atol=1e-5, rtol=1e-4))

    def test_causal_attention_grad(self):
        layer = nn.CausalSelfAttention(3, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 3))
        up = self.rng.normal(size=(2, 3, 3))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)
        # 因果性：修改未来 token 不能影响过去输出
        y1 = layer.forward(x)
        x2 = x.copy()
        x2[:, 2, :] += 10.0
        y2 = layer.forward(x2)
        self.assertTrue(np.allclose(y1[:, :2, :], y2[:, :2, :]))
        self.assertFalse(np.allclose(y1[:, 2, :], y2[:, 2, :]))

    def test_softmax_cross_entropy(self):
        logits = self.rng.normal(size=(3, 5))
        targets = np.array([1, 4, 0])
        loss, dlogits = nn.softmax_cross_entropy(logits, targets)

        def f(z):
            flat = z.reshape(-1, 5)
            lse = np.log(np.sum(np.exp(flat - np.max(flat, axis=-1, keepdims=True)), axis=-1))
            lp = flat - np.max(flat, axis=-1, keepdims=True) - lse[:, None]
            return float(-np.mean(lp[np.arange(3), targets]))

        num = numerical_grad(f, logits)
        self.assertTrue(np.allclose(dlogits, num, atol=1e-5, rtol=1e-4))
        self.assertGreater(loss, 0.0)

    def test_dropout_behavior(self):
        drop = nn.Dropout(0.5, rng=self.rng)
        x = np.ones((100, 4))
        out_train = drop.forward(x)
        self.assertAlmostEqual(float(out_train.mean()), 1.0, delta=0.25)
        drop.eval()
        self.assertTrue(np.allclose(drop.forward(x), x))
        drop.train()
        drop.forward(x)
        self.assertTrue(np.allclose(drop.backward(np.ones_like(x)), drop._mask))

    def test_multihead_attention_grad(self):
        layer = nn.MultiHeadAttention(4, 2, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 4))
        up = self.rng.normal(size=(2, 3, 4))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)
        y1 = layer.forward(x)
        x2 = x.copy()
        x2[:, 2, :] += 10.0
        y2 = layer.forward(x2)
        self.assertTrue(np.allclose(y1[:, :2, :], y2[:, :2, :]))
        self.assertFalse(np.allclose(y1[:, 2, :], y2[:, 2, :]))

    def test_swiglu_grad(self):
        layer = nn.SwiGLU(3, 5, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 3))
        up = self.rng.normal(size=(2, 3, 3))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)

    def test_mse_loss_grad(self):
        pred = self.rng.normal(size=(2, 3))
        target = self.rng.normal(size=(2, 3))
        loss, dpred = nn.mse_loss(pred, target)

        def f(z):
            diff = z - target
            return float(np.mean(diff ** 2))

        num = numerical_grad(f, pred)
        self.assertTrue(np.allclose(dpred, num, atol=1e-6, rtol=1e-5))
        self.assertAlmostEqual(loss, f(pred), places=10)

    def test_conv1d_grad(self):
        layer = nn.Conv1D(2, 3, kernel_size=3, stride=2, padding=1, rng=self.rng)
        x = self.rng.normal(size=(1, 5, 2))
        up = self.rng.normal(size=(1, 3, 3))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)

    def test_conv2d_grad(self):
        layer = nn.Conv2D(2, 2, kernel_size=2, stride=1, padding=1, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 3, 2))
        up = self.rng.normal(size=(1, 4, 4, 2))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)

    def test_maxpool2d_grad(self):
        layer = nn.MaxPool2D(kernel_size=2, stride=2)
        x = self.rng.normal(size=(1, 4, 4, 2))
        up = self.rng.normal(size=(1, 2, 2, 2))
        check_input_grad(self, layer, x, up, atol=1e-6)

    def test_batchnorm_grad(self):
        layer = nn.BatchNorm(3)
        layer.gamma.data[:] = self.rng.normal(1.0, 0.2, size=3)
        layer.beta.data[:] = self.rng.normal(0.0, 0.2, size=3)
        x = self.rng.normal(size=(2, 4, 3))
        up = self.rng.normal(size=(2, 4, 3))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)
        # 评估模式使用滑动统计量，不再依赖 batch 统计
        layer.eval()
        y_eval = layer.forward(x)
        self.assertEqual(y_eval.shape, x.shape)

    def test_lstm_grad(self):
        layer = nn.LSTM(2, 3, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 2))
        up = self.rng.normal(size=(2, 3, 3))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)

    def test_transformer_block_grad(self):
        layer = nn.TransformerBlock(4, 2, 6, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 4))
        up = self.rng.normal(size=(2, 3, 4))
        check_input_grad(self, layer, x, up, atol=1e-4)
        check_param_grads(self, layer, x, up, atol=1e-4)

    def test_transformer_lm_end_to_end_grad(self):
        model = nn.TransformerLM(vocab_size=6, d_model=4, num_layers=1, num_heads=2,
                                 ffn_dim=6, max_seq=8, dropout=0.0, rng=self.rng)
        model.eval()
        idx = np.array([[0, 2, 4], [1, 3, 5]])
        up = self.rng.normal(size=(2, 3, 6))
        check_param_grads(self, model, idx, up, atol=1e-4)

    def test_sequential_matches_module_composition(self):
        seq = nn.Sequential(nn.Linear(3, 4, rng=self.rng), nn.GELU(), nn.Linear(4, 2, rng=self.rng))
        x = self.rng.normal(size=(2, 3))
        up = self.rng.normal(size=(2, 2))
        check_input_grad(self, seq, x, up)
        check_param_grads(self, seq, x, up)


class ToolboxOptimizerTests(unittest.TestCase):
    def test_sgd_momentum_reduces_loss(self):
        p = nn.Param(np.array([3.0, -2.0]), "p")
        opt = nn.SGD([p], lr=0.1, momentum=0.9)

        def loss():
            return float(np.sum(p.data ** 2))

        before = loss()
        for _ in range(20):
            p.grad = 2.0 * p.data
            opt.step()
        self.assertLess(loss(), before)

    def test_adamw_reduces_loss(self):
        p = nn.Param(np.array([3.0, -2.0]), "p")
        opt = nn.AdamW([p], lr=0.05, weight_decay=0.0)

        def loss():
            return float(np.sum(p.data ** 2))

        before = loss()
        for _ in range(100):
            p.grad = 2.0 * p.data
            opt.step()
        self.assertLess(loss(), before * 0.2)

    def test_clip_grad_norm(self):
        p = nn.Param(np.array([3.0, 4.0]), "p")
        p.grad = np.array([3.0, 4.0])
        total = nn.clip_grad_norm([p], 1.0)
        self.assertAlmostEqual(total, 5.0, places=6)
        self.assertAlmostEqual(float(np.linalg.norm(p.grad)), 1.0, places=6)


class ToolboxSchedulerTests(unittest.TestCase):
    def test_cosine_annealing_lr(self):
        p = nn.Param(np.array([1.0]), "p")
        opt = nn.SGD([p], lr=1.0)
        sched = nn.CosineAnnealingLR(opt, total_steps=10, min_lr=0.1)
        self.assertAlmostEqual(sched.lr_at(0), 1.0)
        self.assertAlmostEqual(sched.lr_at(5), 0.55)
        self.assertAlmostEqual(sched.lr_at(10), 0.1)
        for _ in range(10):
            sched.step()
        self.assertAlmostEqual(opt.lr, 0.1)


class ToolboxTensorAutogradTests(unittest.TestCase):
    """ndarray 之上的 Tensor 自动微分封装测试。"""

    def setUp(self):
        self.rng = np.random.default_rng(11)

    def _check(self, make_loss, tensors, atol=1e-5):
        for t in tensors:
            t.zero_grad()
        loss = make_loss()
        loss.backward()
        for t in tensors:
            analytic = t.grad.copy()
            orig = t.data.copy()

            def f(flat):
                t.data[...] = flat.reshape(orig.shape)
                return float(make_loss().item())

            num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
            t.data[...] = orig
            self.assertTrue(np.allclose(analytic, num, atol=atol, rtol=1e-4),
                            f"max diff={np.max(np.abs(analytic - num))}")

    def test_tensor_linear_regression(self):
        x = nn.as_tensor(self.rng.normal(size=(4, 3)))
        w = nn.Tensor(self.rng.normal(size=(3, 2)), requires_grad=True)
        b = nn.Tensor(self.rng.normal(size=(2,)), requires_grad=True)
        y = nn.as_tensor(self.rng.normal(size=(4, 2)))

        def loss():
            return ((x @ w + b - y) ** 2).mean()

        self._check(loss, [w, b])

    def test_tensor_broadcast_and_accumulation(self):
        a = nn.Tensor(np.array([1.0, 2.0, 3.0]), requires_grad=True)
        c = nn.Tensor(np.array([0.5, -1.0, 2.0]), requires_grad=True)

        def loss():
            return (a * c).sum() + (a * a).sum()

        self._check(loss, [a, c])
        # 同一个叶子被使用两次，梯度必须累加
        a.zero_grad()
        ((a * 2.0) + (a * 3.0)).sum().backward()
        self.assertTrue(np.allclose(a.grad, np.full(3, 5.0)))

    def test_tensor_unary_and_shape_ops(self):
        x = nn.Tensor(np.abs(self.rng.normal(size=(2, 3))) + 0.2, requires_grad=True)

        def loss():
            z = x.exp() + x.log() + x.tanh()
            return z.reshape(3, 2).T.sum()

        self._check(loss, [x])

    def test_tensor_axis_reductions(self):
        x = nn.Tensor(self.rng.normal(size=(2, 3, 4)), requires_grad=True)

        def loss():
            return (x.sum(axis=1, keepdims=True) * 0.3).mean(axis=2).sum()

        self._check(loss, [x])

    def test_tensor_indexing(self):
        x = nn.Tensor(self.rng.normal(size=(3, 4)), requires_grad=True)

        def loss():
            return (x[[0, 2], 1:3] * 2.0).sum()

        self._check(loss, [x])

    def test_tensor_ndarray_interop(self):
        raw = np.array([1.0, 2.0, 3.0])
        t = nn.Tensor(raw, requires_grad=True)

        def loss():
            return (raw * t + np.exp(t)).sum()

        self._check(loss, [t])


class ToolboxCheckpointAndGenerateTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(13)

    def test_checkpoint_roundtrip(self):
        model = nn.TransformerLM(vocab_size=6, d_model=4, num_layers=1, num_heads=2,
                                 ffn_dim=6, max_seq=8, dropout=0.0, rng=self.rng)
        model.eval()
        before = nn.state_dict(model)
        idx = np.array([[0, 1, 2, 3]])
        logits_before = model.forward(idx)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/amika_test.npz"
            nn.save_checkpoint(path, model, {"step": 7, "note": "梯度检查点"})
            for _, p in model.parameters():
                p.data[...] = 0.0
            state, meta = nn.load_checkpoint(path, model, strict=True)
            self.assertEqual(meta.get("step"), 7)
            self.assertEqual(meta.get("note"), "梯度检查点")
            self.assertIn("0.W", state)  # TransformerLM.token_emb.W 作为子模块 0 的参数保存
            after = nn.state_dict(model)
            for name in before:
                self.assertTrue(np.array_equal(before[name], after[name]))
            logits_after = model.forward(idx)
            self.assertTrue(np.allclose(logits_before, logits_after))

    def test_transformer_lm_generate_and_param_count(self):
        model = nn.TransformerLM(vocab_size=7, d_model=8, num_layers=1, num_heads=2,
                                 ffn_dim=12, max_seq=8, dropout=0.0, rng=self.rng)
        model.eval()
        out = model.generate(np.array([0, 1, 2]), max_new_tokens=4, temperature=0.0)
        self.assertEqual(out.shape, (7,))
        self.assertTrue(np.all(out[:3] == np.array([0, 1, 2])))
        self.assertTrue(np.all((out >= 0) & (out < 7)))
        out2d = model.generate(np.array([[0, 1]]), max_new_tokens=2, temperature=0.8, top_k=3,
                               rng=self.rng)
        self.assertEqual(out2d.shape, (1, 4))
        self.assertGreater(model.num_parameters(), 0)


class ToolboxTrainingLoopTests(unittest.TestCase):
    def test_transformer_lm_training_loop(self):
        model = nn.TransformerLM(vocab_size=8, d_model=8, num_layers=1, num_heads=2,
                                 ffn_dim=12, max_seq=6, dropout=0.0, rng=np.random.default_rng(17))
        opt = nn.AdamW(model, lr=3e-2, weight_decay=0.0)
        idx = np.array([[0, 1, 2, 3, 4]])
        targets = np.array([[1, 2, 3, 4, 5]])
        losses = []
        for _ in range(25):
            model.zero_grad()
            logits = model.forward(idx)
            loss, dlogits = nn.softmax_cross_entropy(logits.reshape(-1, 8), targets.reshape(-1))
            model.backward(dlogits.reshape(logits.shape))
            nn.clip_grad_norm([p for _, p in model.parameters()], 5.0)
            opt.step()
            losses.append(loss)
        self.assertLess(losses[-1], losses[0] * 0.7)


if __name__ == "__main__":
    unittest.main()