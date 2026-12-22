"""clean-room 自研架构原语测试：mHC 超连接 / GDN 线性注意力 / Engram 条件记忆 / Harmony 线格式。"""
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.harmony_format import (CALL, END, RETURN, HarmonyFormatError, decode_tool_arguments,
                                     parse_messages, render_messages, to_chat_messages,
                                     tool_call_block, tool_result_block)
from amika_ng.selfmodel.cleanroom_layers import (EngramMemory, GatedDeltaNet,
                                                 ManifoldHyperConnection)
from amika_ng.selfmodel import nn
from amika_ng.selfmodel.nn import TransformerLM
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads, numerical_grad


class ManifoldHyperConnectionTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(401)

    def _make(self):
        hc = ManifoldHyperConnection(4, num_streams=3, sinkhorn_iters=20, rng=self.rng)
        hc.W_res.data[...] = self.rng.normal(0.0, 1.0, size=(3, 3))
        hc.b_res.data[...] = self.rng.normal(0.0, 0.3, size=9)
        return hc

    def test_manifold_properties(self):
        hc = self._make()
        X = self.rng.normal(size=(2, 3, 3, 4))
        x_in = hc.project(X)
        self.assertEqual(x_in.shape, (2, 3, 4))
        H = hc._cache[6]
        self.assertTrue(np.all(H >= 0.0))
        self.assertTrue(np.allclose(H.sum(axis=-1), 1.0, atol=1e-2))
        self.assertTrue(np.allclose(H.sum(axis=-2), 1.0, atol=1e-2))
        _, _, _, _, _, _, _, h_pre, h_post, _ = hc._cache
        self.assertTrue(np.all((h_pre > 0.0) & (h_pre < 1.0)))
        self.assertTrue(np.all((h_post > 0.0) & (h_post < 1.0)))

    def test_gradients_inputs_and_params(self):
        hc = self._make()
        rng = np.random.default_rng(402)
        X = rng.normal(size=(2, 3, 3, 4))
        f_out = rng.normal(size=(2, 3, 4))
        U = rng.normal(size=(2, 3, 3, 4))
        V = rng.normal(size=(2, 3, 4))

        def loss(x_, f_):
            xin = hc.project(x_)
            return float(np.sum(hc.combine(x_, f_) * U) + np.sum(xin * V))

        hc.zero_grad()
        hc.project(X)
        hc.combine(X, f_out)
        dX, df = hc.backward(U, V)
        self.assertTrue(np.allclose(dX, numerical_grad(lambda z: loss(z, f_out), X), atol=1e-5, rtol=1e-4),
                        f"dX max diff={np.max(np.abs(dX - numerical_grad(lambda z: loss(z, f_out), X)))}")
        num_f = numerical_grad(lambda z: loss(X, z), f_out)
        self.assertTrue(np.allclose(df, num_f, atol=1e-5, rtol=1e-4),
                        f"df max diff={np.max(np.abs(df - num_f))}")
        for name, p in hc.parameters():
            orig = p.data.copy()
            ana = p.grad.copy()

            def fp(flat, p=p, orig=orig):
                p.data[...] = flat.reshape(orig.shape)
                return loss(X, f_out)

            num = numerical_grad(fp, orig.ravel()).reshape(orig.shape)
            p.data[...] = orig
            self.assertTrue(np.allclose(ana, num, atol=1e-5, rtol=1e-4),
                            f"{name} max diff={np.max(np.abs(ana - num))}")


class GatedDeltaNetTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(411)

    def test_shape_and_gradients(self):
        layer = GatedDeltaNet(8, 2, rng=self.rng)
        x = self.rng.normal(size=(2, 4, 8))
        up = self.rng.normal(size=(2, 4, 8))
        y = layer.forward(x)
        self.assertEqual(y.shape, x.shape)
        check_input_grad(self, layer, x, up, atol=1e-5)
        check_param_grads(self, layer, x, up, atol=1e-5)

    def test_causality(self):
        layer = GatedDeltaNet(8, 2, rng=self.rng)
        x = self.rng.normal(size=(1, 5, 8))
        y = layer.forward(x)
        x2 = x.copy()
        x2[:, 3:, :] += 5.0
        y2 = layer.forward(x2)
        self.assertTrue(np.allclose(y[:, :3, :], y2[:, :3, :], atol=1e-12))
        self.assertFalse(np.allclose(y[:, 3:, :], y2[:, 3:, :]))

    def test_reject_bad_heads(self):
        with self.assertRaises(ValueError):
            GatedDeltaNet(7, 2)


class EngramMemoryTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(421)

    def test_gate_and_zero_value(self):
        mem = EngramMemory(6, n_slots=23, orders=(2, 3), heads=2, rng=self.rng)
        x = self.rng.normal(size=(2, 4, 6))
        ids = self.rng.integers(0, 10, size=(2, 4))
        out = mem.forward(x, ids)
        self.assertEqual(out.shape, x.shape)
        alpha = mem._cache[-1]
        self.assertTrue(np.all((alpha > 0.0) & (alpha < 1.0)))
        mem.Wv.data[...] = 0.0
        self.assertTrue(np.allclose(mem.forward(x, ids), x))
        self.assertFalse(np.allclose(out, x))

    def test_input_and_param_gradients(self):
        mem = EngramMemory(5, n_slots=13, orders=(2,), heads=2, rng=self.rng)
        x = self.rng.normal(size=(2, 3, 5))
        ids = np.array([[1, 2, 3], [4, 2, 1]], dtype=np.int64)
        up = self.rng.normal(size=(2, 3, 5))
        # check_input_grad 只接受单输入，这里手写 (x 与 token ids 双输入) 的数值梯度
        mem.zero_grad()
        mem.forward(x, ids)
        dx = mem.backward(up)

        def loss_x(z):
            return float(np.sum(mem.forward(z, ids) * up))

        num_x = numerical_grad(loss_x, x)
        self.assertTrue(np.allclose(dx, num_x, atol=1e-5, rtol=1e-4),
                        f"dx max diff={np.max(np.abs(dx - num_x))}")
        for name, p in mem.parameters():
            orig = p.data.copy()
            ana = p.grad.copy()

            def fp(flat, p=p, orig=orig):
                p.data[...] = flat.reshape(orig.shape)
                return float(np.sum(mem.forward(x, ids) * up))

            num = numerical_grad(fp, orig.ravel()).reshape(orig.shape)
            p.data[...] = orig
            self.assertTrue(np.allclose(ana, num, atol=1e-5, rtol=1e-4),
                            f"{name} max diff={np.max(np.abs(ana - num))}")

    def test_unused_slots_get_zero_grad(self):
        mem = EngramMemory(4, n_slots=101, orders=(2,), heads=1, rng=self.rng)
        x = self.rng.normal(size=(1, 3, 4))
        ids = np.array([[0, 0, 0]], dtype=np.int64)
        mem.zero_grad()
        mem.forward(x, ids)
        mem.backward(self.rng.normal(size=(1, 3, 4)))
        used = set(mem._slots(ids)[0].reshape(-1).tolist())
        grad = mem.tables[0].grad
        for row in range(101):
            if row in used:
                continue
            self.assertTrue(np.allclose(grad[row], 0.0))


class HarmonyFormatTests(unittest.TestCase):
    def _sample(self):
        return [
            {"role": "system", "channel": "final", "content": "你是东方青龙。"},
            {"role": "user", "channel": "final", "content": "查一下 北京 天气"},
            {"role": "assistant", "channel": "analysis", "content": "先调用工具"},
            tool_call_block("get_weather", {"city": "北京", "unit": "c"}),
            tool_result_block("get_weather", "{\"temp\": 3}"),
            {"role": "assistant", "channel": "final", "content": "北京今天 3℃。"},
        ]

    def test_roundtrip(self):
        msgs = self._sample()
        text = render_messages(msgs)
        self.assertIn(CALL, text)
        self.assertIn(RETURN, text)
        got = parse_messages(text)
        self.assertEqual(got, msgs)
        self.assertEqual(render_messages(got), text)
        tc = [m for m in got if m.get("tool_call")][0]
        self.assertEqual(decode_tool_arguments(tc), {"city": "北京", "unit": "c"})

    def test_to_chat_messages(self):
        chat = to_chat_messages(self._sample())
        self.assertEqual(chat[3]["role"], "assistant")
        self.assertEqual(chat[3]["tool_calls"][0]["function"]["name"], "get_weather")
        self.assertEqual(chat[4]["name"], "get_weather")

    def test_invalid_cases(self):
        with self.assertRaises(HarmonyFormatError):
            render_messages([{"role": "nope", "content": "x"}])
        with self.assertRaises(HarmonyFormatError):
            render_messages([{"role": "user", "channel": "analysis", "content": "x"}])
        with self.assertRaises(HarmonyFormatError):
            render_messages([{"role": "tool", "content": "x"}])
        with self.assertRaises(HarmonyFormatError):
            parse_messages("garbage")
        with self.assertRaises(HarmonyFormatError):
            parse_messages("<|start|>user<|channel|>final<|message|>hi")
        with self.assertRaises(HarmonyFormatError):
            parse_messages("<|start|>user<|channel|>final<|message|>hi<|call|>")
        with self.assertRaises(HarmonyFormatError):
            parse_messages("<|start|>user<|channel|>bogus<|message|>hi<|end|>")
        with self.assertRaises(HarmonyFormatError):
            decode_tool_arguments({"role": "assistant", "content": "{}"})
        self.assertEqual(parse_messages(""), [])


class LMWiringTests(unittest.TestCase):
    """GDN 作为 token mixer、Engram 作为条件记忆接入 TransformerBlock / TransformerLM 的端到端校验。"""

    def setUp(self):
        self.rng = np.random.default_rng(431)

    def test_gdn_block_gradcheck(self):
        from amika_ng.selfmodel.nn import TransformerBlock
        blk = TransformerBlock(8, 2, 16, self.rng, mixer_type="gdn")
        self.assertIsInstance(blk.attn, GatedDeltaNet)
        x = self.rng.normal(size=(2, 4, 8))
        up = self.rng.normal(size=(2, 4, 8))
        check_input_grad(self, blk, x, up, atol=1e-5)
        check_param_grads(self, blk, x, up, atol=1e-5)

    def test_gdn_lm_training_step(self):
        model = TransformerLM(vocab_size=10, d_model=8, num_layers=2, num_heads=2, ffn_dim=16,
                              max_seq=8, dropout=0.0, rng=np.random.default_rng(432), mixer_type="gdn")
        self.assertIsInstance(model.blocks[0].attn, GatedDeltaNet)
        opt = nn.AdamW(model, lr=0.05, weight_decay=0.0)
        idx = np.array([[1, 2, 3, 4], [5, 6, 7, 8]], dtype=np.int64)
        tgt = np.array([[2, 3, 4, 5], [6, 7, 8, 1]], dtype=np.int64)
        losses = []
        for _ in range(6):
            opt.zero_grad()
            loss, dl = nn.softmax_cross_entropy(model.forward(idx), tgt)
            model.backward(dl)
            opt.step()
            losses.append(loss)
        self.assertLess(losses[-1], losses[0])

    def test_engram_lm_gradcheck_and_step(self):
        model = TransformerLM(vocab_size=10, d_model=8, num_layers=1, num_heads=2, ffn_dim=16,
                              max_seq=8, dropout=0.0, rng=np.random.default_rng(433),
                              use_engram=True, engram_slots=13)
        self.assertIsInstance(model.engram, EngramMemory)
        idx = np.array([[1, 2, 3, 4], [2, 5, 1, 7]], dtype=np.int64)
        up = np.random.default_rng(434).normal(size=(2, 4, 10))

        def fwd():
            return float(np.sum(model.forward(idx) * up))

        model.zero_grad()
        model.forward(idx)
        model.backward(up)
        params = dict(model.parameters())
        for name in ["2.E0", "2.E1", "2.Wk", "2.Wv", "0.W"]:
            self.assertIn(name, params)
            p = params[name]
            orig = p.data.copy()
            ana = p.grad.copy()

            def f(flat, p=p, orig=orig):
                p.data[...] = flat.reshape(orig.shape)
                return fwd()

            num = numerical_grad(f, orig.ravel()).reshape(orig.shape)
            p.data[...] = orig
            self.assertTrue(np.allclose(ana, num, atol=2e-5, rtol=1e-4),
                            f"{name} max diff={np.max(np.abs(ana - num))}")
        opt = nn.AdamW(model, lr=0.05, weight_decay=0.0)
        tgt = np.array([[2, 3, 4, 5], [5, 1, 7, 1]], dtype=np.int64)
        losses = []
        for _ in range(6):
            opt.zero_grad()
            loss, dl = nn.softmax_cross_entropy(model.forward(idx), tgt)
            model.backward(dl)
            opt.step()
            losses.append(loss)
        self.assertLess(losses[-1], losses[0])

    def test_invalid_mixer(self):
        from amika_ng.selfmodel.nn import TransformerBlock
        with self.assertRaises(ValueError):
            TransformerBlock(8, 2, 16, self.rng, mixer_type="mlp")


if __name__ == "__main__":
    unittest.main()