import json
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


class CapabilityCoreMigrationTests(unittest.TestCase):
    def test_legacy_hub_removed_and_capabilities_are_core(self):
        self.assertFalse((ROOT / "amika_ng" / "supercapabilities.py").exists())
        from amika_ng.selfmodel import capabilities as caps
        from amika_ng.selfmodel import toolbox
        reg = toolbox.discover_modules()
        info = reg["amika_ng.selfmodel.capabilities"]
        self.assertEqual(info["lane"], "selfmodel_core")
        self.assertGreaterEqual(len(caps.CAPABILITY_SPECS), 140)
        self.assertTrue(hasattr(caps, "CapabilityDispatcher"))

    def test_ndarray_routing_and_matrix(self):
        from amika_ng.selfmodel import capabilities as caps
        mat = caps.capability_matrix()
        self.assertIsInstance(mat, np.ndarray)
        self.assertEqual(mat.shape[0], len(caps.CAPABILITY_SPECS))
        self.assertEqual(mat.ndim, 2)
        routed = caps.rank_capabilities("business.calc", top_k=3)
        self.assertTrue(routed)
        self.assertEqual(routed[0]["spec"]["name"], "business.calc")
        self.assertTrue(np.isfinite(routed[0]["score"]))

    def test_dispatcher_runs_builtin_business_calc(self):
        from amika_ng.selfmodel.capabilities import CapabilityDispatcher
        class _Cfg(dict):
            pass
        disp = CapabilityDispatcher(_Cfg(), auto_bind=False)
        r = disp.invoke("business.calc", {"action": "breakeven", "fixed_costs": 1000,
                                          "price": 50, "unit_cost": 20})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["breakeven_units"], 34)


class PhaseP0P5Tests(unittest.TestCase):
    def test_phase_gate_all_ok(self):
        env = dict(**__import__("os").environ)
        env["PYTHONIOENCODING"] = "utf-8"
        cp = subprocess.run([sys.executable, str(ROOT / "scripts" / "phase_gate.py"), "--json"],
                            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", env=env)
        report = json.loads(cp.stdout)
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertTrue(report["ok"])
        for key in ("architecture", "P0", "P1", "P2", "P3", "P4", "P5"):
            self.assertTrue(report["checks"][key]["ok"], (key, report["checks"][key]))

    def test_scaling_profiles_moe_attention_and_tokens(self):
        from amika_ng.selfmodel import scaling
        for name in ("nano", "small", "medium", "large"):
            est = scaling.estimate_resources(name)
            self.assertGreater(est["parameters"], 0)
            self.assertGreater(est["kv_cache_bytes_per_token"], 0)
        moe = scaling.MoEExperts(6, 3, rng=np.random.default_rng(2))
        x = np.random.default_rng(3).normal(size=(4, 6))
        y = moe.forward(x)
        self.assertEqual(y.shape, x.shape)
        dx = moe.backward(np.ones_like(y))
        self.assertEqual(dx.shape, x.shape)
        self.assertGreaterEqual(moe.aux_loss, 0.0)
        params = [p for _, p in moe.parameters()]
        self.assertGreater(len(params), 6)
        q = np.random.default_rng(4).normal(size=(1, 2, 6, 3))
        k = np.random.default_rng(5).normal(size=(1, 2, 6, 3))
        v = np.random.default_rng(6).normal(size=(1, 2, 6, 3))
        a = scaling.chunked_causal_attention(q, k, v, block_size=2)
        b = scaling.chunked_causal_attention(q, k, v, block_size=6)
        self.assertLess(float(np.max(np.abs(a - b))), 1e-10)
        toks, mids = scaling.pack_multimodal_tokens(
            {"text": np.ones((2, 4)), "image": np.zeros((3, 4)), "audio": np.ones((1, 4))}, dim=4)
        self.assertEqual(toks.shape, (6, 4))
        self.assertEqual(mids.shape, (6,))

    def test_inference_quantization_and_paged_kv_cache(self):
        from amika_ng.selfmodel import inference_runtime as ir
        rng = np.random.default_rng(7)
        w = rng.normal(size=(8, 4)).astype(np.float32)
        q, s = ir.quantize_matrix_int8(w, axis=0)
        self.assertEqual(q.dtype, np.int8)
        self.assertEqual(q.shape, w.shape)
        self.assertLess(float(np.max(np.abs(ir.dequantize_int8(q, s, axis=0) - w))), 0.05)
        x = rng.normal(size=(2, 4)).astype(np.float32)
        y = ir.quantized_linear(x, q, s)
        self.assertLess(float(np.max(np.abs(y - x @ w.T))), 0.15)
        q1, s1 = ir.quantize_matrix_int8(w, axis=1)
        self.assertLess(float(np.max(np.abs(ir.dequantize_int8(q1, s1, axis=1) - w))), 0.05)
        cache = ir.PagedKVCache(2, 2, 3, max_blocks=5, block_size=2)
        k = np.arange(5 * 2 * 3, dtype=np.float32).reshape(5, 2, 3)
        v = k + 1
        cache.append("a", 0, k, v)
        cache.append("b", 0, k[:2], v[:2])
        got_k, got_v = cache.get("a", 0)
        self.assertTrue(np.array_equal(got_k, k))
        self.assertTrue(np.array_equal(got_v, v))
        self.assertEqual(cache.length("b"), 2)
        self.assertEqual(cache.usage()["sequences"], 2)
        self.assertTrue(cache.free("a"))
        self.assertFalse(cache.free("a"))
        att = ir.kv_cache_attention(np.ones((2, 3)), k, v)
        self.assertEqual(att.shape, (2, 3))


if __name__ == "__main__":
    unittest.main()