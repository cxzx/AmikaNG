"""混动训练/推理引擎测试：NumPy 主核心闭环 + 可选后端探测与回退。"""
import tempfile
import unittest

import amika_ng  # noqa: F401  先挂载私有运行时，保证唯一 numpy
import numpy as np

from amika_ng.selfmodel import hybrid


class HybridEngineTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(23)

    def test_probe_backends(self):
        probe = hybrid.probe_backends()
        self.assertTrue(probe[hybrid.PRIMARY_BACKEND]["available"])
        for name in hybrid.OPTIONAL_BACKENDS:
            self.assertIn(name, probe)
            self.assertIn("available", probe[name])
            self.assertIn("reason", probe[name])

    def test_resolve_backend_fallback_and_strict(self):
        self.assertEqual(hybrid.resolve_backend("nonexistent_backend", fallback=True),
                         hybrid.PRIMARY_BACKEND)
        with self.assertRaises(RuntimeError):
            hybrid.resolve_backend("nonexistent_backend", fallback=False)
        # 未安装 torch/jax 时请求它们会进入纯 NumPy 自研兼容层；其它外部后端回退主核心
        for name in hybrid.OPTIONAL_BACKENDS:
            if not hybrid.probe_backends()[name]["available"]:
                expected = {"torch": "torch_compat", "jax": "jax_compat"}.get(name, hybrid.PRIMARY_BACKEND)
                self.assertEqual(hybrid.resolve_backend(name, fallback=True), expected)

    def test_detect_hardware_shape(self):
        hw = hybrid.detect_hardware()
        self.assertGreaterEqual(hw["cpu_count"], 1)
        self.assertIn("suggested_backend", hw)
        self.assertIn("system", hw)

    def test_numpy_backend_train_eval_generate(self):
        be = hybrid.NumpyBackend(vocab_size=8, d_model=8, num_layers=1, num_heads=2,
                                 ffn_dim=12, max_seq=8, lr=3e-2, weight_decay=0.0, seed=3)
        idx = np.array([[0, 1, 2, 3, 4]])
        tgt = np.array([[1, 2, 3, 4, 5]])
        first = be.train_step(idx, tgt)["loss"]
        last = first
        for _ in range(30):
            last = be.train_step(idx, tgt)["loss"]
        self.assertLess(last, first * 0.8)
        ev = be.evaluate([(idx, tgt)])
        self.assertEqual(ev["tokens"], 5.0)
        self.assertGreater(ev["loss"], 0.0)
        out = be.generate(np.array([0, 1, 2]), max_new_tokens=3, temperature=0.0)
        self.assertEqual(out.shape, (6,))
        self.assertTrue(np.all(out[:3] == np.array([0, 1, 2])))
        info = be.describe()
        self.assertEqual(info["backend"], hybrid.PRIMARY_BACKEND)
        self.assertGreater(info["parameter_count"], 0)
        self.assertEqual(info["step"], 31)

    def test_hybrid_engine_checkpoint_roundtrip(self):
        eng = hybrid.HybridEngine(backend="numpy_primary", vocab_size=8, d_model=8,
                                  num_layers=1, num_heads=2, ffn_dim=12, max_seq=8,
                                  lr=1e-2, weight_decay=0.0, seed=4)
        idx = np.array([[0, 1, 2, 3, 4]])
        tgt = np.array([[1, 2, 3, 4, 5]])
        hist = eng.fit([(idx, tgt)], epochs=3)
        self.assertEqual(len(hist), 3)
        self.assertEqual(eng.step, 3)
        logits_before = eng.model.forward(idx)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/hybrid.npz"
            eng.save(path, extra={"note": "混动闭环"})
            eng2 = hybrid.HybridEngine.from_checkpoint(path)
            self.assertEqual(eng2.impl.config["d_model"], 8)
            self.assertEqual(eng2.step, 3)
            self.assertEqual(eng2.requested_backend, hybrid.PRIMARY_BACKEND)
            logits_after = eng2.model.forward(idx)
            self.assertTrue(np.allclose(logits_before, logits_after))
            eng2.evaluate([(idx, tgt)])
            # 直接加载已有引擎
            eng3 = hybrid.HybridEngine(backend="numpy_primary", vocab_size=8, d_model=8,
                                       num_layers=1, num_heads=2, ffn_dim=12, max_seq=8,
                                       lr=1e-2, weight_decay=0.0, seed=99)
            eng3.load(path)
            self.assertEqual(eng3.step, 3)
            self.assertTrue(np.allclose(eng3.model.forward(idx), logits_before))

    def test_compat_backends_available_without_install(self):
        # torch/jax 名称解析到纯 NumPy 自研兼容层，不需要本地安装
        self.assertEqual(hybrid.resolve_backend("torch", fallback=False), "torch_compat")
        self.assertEqual(hybrid.resolve_backend("jax", fallback=False), "jax_compat")
        for name, expected in (("torch", "torch_compat"), ("jax", "jax_compat")):
            eng = hybrid.HybridEngine(backend=name, fallback=False, vocab_size=8, d_model=8,
                                      num_layers=1, num_heads=2, ffn_dim=12, max_seq=8)
            self.assertEqual(eng.impl.name, expected)
            self.assertEqual(eng.describe()["backend"], expected)
            self.assertFalse(eng.describe()["requires_" + expected.split("_")[0]])
        # 未知后端必须明确报错，而不是伪装成功
        with self.assertRaises(RuntimeError):
            hybrid.HybridEngine(backend="not_a_backend", fallback=False, vocab_size=8, d_model=8,
                                num_layers=1, num_heads=2, ffn_dim=12, max_seq=8)


if __name__ == "__main__":
    unittest.main()