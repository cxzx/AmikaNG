"""PyTorch/JAX 自研兼容层测试：不安装 torch/jax 也能完成权重互通与后端闭环。"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import compat, hybrid, nn


def _small_model(seed=0):
    return nn.TransformerLM(vocab_size=8, d_model=8, num_layers=2, num_heads=2,
                            ffn_dim=12, max_seq=8, dropout=0.0, tie_weights=True,
                            rng=np.random.default_rng(seed))


class TorchCompatTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(31)

    def test_torch_state_dict_layout_and_roundtrip(self):
        model = _small_model(0)
        model.eval()
        idx = np.array([[0, 1, 2, 3], [4, 5, 6, 7]])
        logits = model.forward(idx)
        state = compat.to_torch_state_dict(model)
        self.assertIn("token_emb.weight", state)
        self.assertIn("pos_emb", state)
        self.assertIn("blocks.0.attn.Wq", state)
        self.assertIn("blocks.1.ffn.Wg", state)
        self.assertIn("ln_f.weight", state)
        self.assertNotIn("lm_head.weight", state)  # tie_weights=True
        # PyTorch Linear 约定为 (out, in)
        self.assertEqual(state["blocks.0.ffn.Wg"].shape, (12, 8))
        self.assertEqual(state["blocks.0.attn.Wq"].shape, (8, 8))
        self.assertEqual(state["token_emb.weight"].shape, (8, 8))

        target = _small_model(99)
        compat.from_torch_state_dict(target, state)
        target.eval()
        self.assertTrue(np.allclose(target.forward(idx), logits, atol=1e-5))

    def test_torch_state_dict_save_load_npz(self):
        model = _small_model(1)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/torch_compat.npz"
            compat.save_torch_state_dict_npz(path, model, metadata={"source": "unit"})
            loaded = _small_model(2)
            state = compat.load_torch_state_dict_npz(path, loaded)
            self.assertIn("blocks.0.ln1.weight", state)
            a = compat.to_torch_state_dict(model)
            b = compat.to_torch_state_dict(loaded)
            for k in a:
                self.assertTrue(np.array_equal(a[k], b[k]), k)

    def test_torch_tensor_duck_typing(self):
        class FakeTensor:
            def __init__(self, arr):
                self._arr = arr

            def detach(self):
                return self

            def cpu(self):
                return self

            def numpy(self):
                return self._arr

        model = _small_model(3)
        state = {k: FakeTensor(v) for k, v in compat.to_torch_state_dict(model).items()}
        target = _small_model(4)
        compat.from_torch_state_dict(target, state)
        a, b = compat.to_torch_state_dict(model), compat.to_torch_state_dict(target)
        for k in a:
            self.assertTrue(np.allclose(a[k], b[k]))

    def test_torch_mismatch_reports_error(self):
        model = _small_model(5)
        state = compat.to_torch_state_dict(model)
        state.pop("ln_f.weight")
        with self.assertRaises(ValueError):
            compat.from_torch_state_dict(_small_model(6), state, strict=True)

    def test_torch_compat_backend_train_save_restore(self):
        eng = hybrid.HybridEngine(backend="torch", fallback=False, vocab_size=8, d_model=8,
                                  num_layers=1, num_heads=2, ffn_dim=12, max_seq=8,
                                  lr=3e-2, weight_decay=0.0, seed=7)
        self.assertEqual(eng.impl.name, "torch_compat")
        idx = np.array([[0, 1, 2, 3, 4]])
        tgt = np.array([[1, 2, 3, 4, 5]])
        first = eng.train_step(idx, tgt)["loss"]
        last = first
        for _ in range(20):
            last = eng.train_step(idx, tgt)["loss"]
        self.assertLess(last, first * 0.9)
        info = eng.describe()
        self.assertEqual(info["compat"], "torch_state_dict")
        self.assertFalse(info["requires_torch"])
        # 兼容 state_dict 与内部 state_dict 能互转
        tsd = eng.impl.torch_state_dict()
        self.assertIn("token_emb.weight", tsd)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/eng_torch_compat.npz"
            eng.save(path)
            restored = hybrid.HybridEngine.from_checkpoint(path)
            self.assertEqual(restored.impl.name, "torch_compat")
            self.assertEqual(restored.step, 21)
            self.assertTrue(np.allclose(restored.model.forward(idx), eng.model.forward(idx)))


class JaxCompatTests(unittest.TestCase):
    def test_jax_pytree_roundtrip(self):
        model = _small_model(10)
        model.eval()
        idx = np.array([[0, 2, 4, 6]])
        logits = model.forward(idx)
        tree = compat.to_jax_pytree(model)
        params = tree["params"]
        self.assertIn("token_emb", params)
        self.assertEqual(len(params["blocks"]), 2)
        self.assertIn("ln1", params["blocks"][0])
        self.assertIn("attn", params["blocks"][0])
        target = _small_model(11)
        compat.from_jax_pytree(target, tree)
        target.eval()
        self.assertTrue(np.allclose(target.forward(idx), logits, atol=1e-5))

    def test_jax_flat_dotted_import(self):
        model = _small_model(12)
        tree = compat.to_jax_pytree(model)
        flat = {
            "params.token_emb.embedding": tree["params"]["token_emb"]["embedding"],
            "params.pos_emb": tree["params"]["pos_emb"],
            "params.blocks.0.ln1.scale": tree["params"]["blocks"][0]["ln1"]["scale"],
            "params.blocks.0.attn.Wq": tree["params"]["blocks"][0]["attn"]["Wq"],
            "params.blocks.0.attn.Wk": tree["params"]["blocks"][0]["attn"]["Wk"],
            "params.blocks.0.attn.Wv": tree["params"]["blocks"][0]["attn"]["Wv"],
            "params.blocks.0.attn.Wo": tree["params"]["blocks"][0]["attn"]["Wo"],
            "params.blocks.0.ln2.scale": tree["params"]["blocks"][0]["ln2"]["scale"],
            "params.blocks.0.ffn.Wg": tree["params"]["blocks"][0]["ffn"]["Wg"],
            "params.blocks.0.ffn.Wu": tree["params"]["blocks"][0]["ffn"]["Wu"],
            "params.blocks.0.ffn.Wd": tree["params"]["blocks"][0]["ffn"]["Wd"],
            "params.blocks.1.ln1.scale": tree["params"]["blocks"][1]["ln1"]["scale"],
            "params.blocks.1.attn.Wq": tree["params"]["blocks"][1]["attn"]["Wq"],
            "params.blocks.1.attn.Wk": tree["params"]["blocks"][1]["attn"]["Wk"],
            "params.blocks.1.attn.Wv": tree["params"]["blocks"][1]["attn"]["Wv"],
            "params.blocks.1.attn.Wo": tree["params"]["blocks"][1]["attn"]["Wo"],
            "params.blocks.1.ln2.scale": tree["params"]["blocks"][1]["ln2"]["scale"],
            "params.blocks.1.ffn.Wg": tree["params"]["blocks"][1]["ffn"]["Wg"],
            "params.blocks.1.ffn.Wu": tree["params"]["blocks"][1]["ffn"]["Wu"],
            "params.blocks.1.ffn.Wd": tree["params"]["blocks"][1]["ffn"]["Wd"],
            "params.ln_f.scale": tree["params"]["ln_f"]["scale"],
        }
        target = _small_model(13)
        compat.from_jax_pytree(target, flat)
        a = compat.to_jax_pytree(model)["params"]
        b = compat.to_jax_pytree(target)["params"]
        self.assertTrue(np.allclose(a["token_emb"]["embedding"], b["token_emb"]["embedding"]))
        self.assertTrue(np.allclose(a["ln_f"]["scale"], b["ln_f"]["scale"]))

    def test_jax_compat_backend_train_restore(self):
        eng = hybrid.HybridEngine(backend="jax", fallback=False, vocab_size=8, d_model=8,
                                  num_layers=1, num_heads=2, ffn_dim=12, max_seq=8,
                                  lr=3e-2, weight_decay=0.0, seed=21)
        self.assertEqual(eng.impl.name, "jax_compat")
        idx = np.array([[0, 1, 2, 3]])
        tgt = np.array([[1, 2, 3, 4]])
        first = eng.train_step(idx, tgt)["loss"]
        last = first
        for _ in range(15):
            last = eng.train_step(idx, tgt)["loss"]
        self.assertLess(last, first * 0.9)
        tree = eng.impl.jax_pytree()
        self.assertIn("params", tree)
        with tempfile.TemporaryDirectory() as td:
            path = td + "/eng_jax_compat.npz"
            eng.save(path)
            restored = hybrid.HybridEngine.from_checkpoint(path)
            self.assertEqual(restored.impl.name, "jax_compat")
            self.assertEqual(restored.step, 16)
            self.assertTrue(np.allclose(restored.model.forward(idx), eng.model.forward(idx)))


if __name__ == "__main__":
    unittest.main()