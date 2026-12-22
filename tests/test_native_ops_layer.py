"""0.38.0 原生算子桥与研发后端探测回归。"""
from __future__ import annotations

import unittest

import numpy as np

from amika_ng.selfmodel import native_ops
from amika_ng.selfmodel.hybrid import HybridEngine, probe_backends


class NativeOpsTests(unittest.TestCase):
    def test_backend_info_contract(self):
        info = native_ops.backend_info()
        self.assertIn(info["backend"], ("native", "numpy"))
        self.assertEqual(info["abi"], "float32-row-major-c")
        self.assertTrue(info["cpp_source"].endswith("amika_ops.cpp"))
        self.assertTrue(info["cuda_source"].endswith("amika_ops.cu"))

    def test_matmul_add_relu(self):
        a = np.array([[1, 2], [3, 4]], dtype=np.float32)
        b = np.array([[5, 6], [7, 8]], dtype=np.float32)
        np.testing.assert_allclose(native_ops.matmul(a, b), a @ b, rtol=1e-5)
        np.testing.assert_allclose(native_ops.add(a, b), a + b, rtol=1e-5)
        x = np.array([-2, -1, 0, 3], dtype=np.float32)
        np.testing.assert_allclose(native_ops.relu(x), [0, 0, 0, 3])

    def test_softmax_and_layernorm(self):
        x = np.array([[1, 2, 3], [0, 0, 0]], dtype=np.float32)
        sm = native_ops.softmax(x)
        np.testing.assert_allclose(sm.sum(axis=1), [1, 1], rtol=1e-5)
        ln = native_ops.layernorm(np.array([[1, 2, 3, 4]], dtype=np.float32),
                                  weight=np.ones(4, dtype=np.float32),
                                  bias=np.zeros(4, dtype=np.float32))
        self.assertAlmostEqual(float(ln.mean()), 0.0, places=5)
        self.assertAlmostEqual(float(ln.std()), 1.0, places=2)

    def test_hybrid_reports_native_layer_and_frameworks(self):
        probes = probe_backends()
        self.assertIn("native_ops", probes)
        self.assertIn("torch", probes)
        self.assertIn("jax", probes)
        self.assertEqual(probes["native_ops"]["role"], "native_operator_layer")
        eng = HybridEngine(backend="auto", vocab_size=64)
        self.assertEqual(eng.backend_name, "numpy_primary")
        info = eng.describe()
        self.assertIn("backend", info)


class NumpyPrimaryCoreTests(unittest.TestCase):
    def test_ndcore_is_pure_ndarray(self):
        from amika_ng.selfmodel import ndcore
        info = ndcore.describe()
        self.assertEqual(info["primary_backend"], "numpy_primary")
        self.assertEqual(info["tensor_type"], "numpy.ndarray")
        self.assertEqual(info["external_ml_dependencies"], [])
        a = np.array([[1, 2], [3, 4]], dtype=np.float32)
        b = np.array([[5, 6], [7, 8]], dtype=np.float32)
        out = ndcore.matmul(a, b)
        self.assertIsInstance(out, np.ndarray)
        np.testing.assert_allclose(out, a @ b)
        np.testing.assert_allclose(ndcore.relu([-1, 2]), [0, 2])
        np.testing.assert_allclose(ndcore.softmax([[1, 2, 3]]).sum(axis=-1), [1])

    def test_attention_layernorm_topk(self):
        from amika_ng.selfmodel import ndcore
        q = np.ones((1, 2, 4), dtype=np.float32)
        out, w = ndcore.scaled_dot_product_attention(q, q, q, causal=True)
        self.assertEqual(out.shape, (1, 2, 4))
        np.testing.assert_allclose(w.sum(axis=-1), 1.0, rtol=1e-5)
        ln = ndcore.layernorm(np.array([[1, 2, 3, 4]], dtype=np.float32))
        self.assertAlmostEqual(float(ln.mean()), 0.0, places=5)
        self.assertEqual(ndcore.topk([1, 5, 3], 2)[0][0], 1)

    def test_numpy_primary_is_default_and_native_is_opt_in(self):
        from amika_ng.selfmodel import native_ops
        info = native_ops.backend_info()
        self.assertEqual(info["primary_mode"], "numpy_primary")
        self.assertEqual(info["backend"], "numpy")
        self.assertFalse(info["native_opt_in"])


if __name__ == "__main__":
    unittest.main()