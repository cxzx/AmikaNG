"""FFN 预激活限幅（clean-room 借鉴 gpt-oss SwiGLU clamp 思想，自研实现）正确性测试。

覆盖：nn.SwiGLU clamp_limit、SelfLM act_limit、LatentMoELM act_limit。
全部手写 NumPy 有限差分梯度校验；限幅关闭时与旧行为逐位一致。
"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.nn import SwiGLU
from amika_ng.selfmodel.model import SelfLM
from amika_ng.selfmodel.latent_moe import LatentMoELM


def _batch(seed=7, B=1, T=6, V=24):
    rng = np.random.default_rng(seed)
    ids = rng.integers(0, V, (B, T))
    tg = rng.integers(0, V, (B, T))
    tg[:, -1] = -100
    return ids, tg


def _numgrad(loss_fn, arr, idxs, eps=1e-5):
    out = []
    for i in idxs:
        orig = arr.flat[i]
        arr.flat[i] = orig + eps
        lp = loss_fn()
        arr.flat[i] = orig - eps
        lm = loss_fn()
        arr.flat[i] = orig
        out.append((lp - lm) / (2 * eps))
    return np.array(out)


def test_swiglu_clamp_gradcheck():
    rng = np.random.default_rng(5)
    m = SwiGLU(8, 16, rng=np.random.default_rng(1), clamp_limit=0.5)
    x = rng.normal(0, 3.0, (2, 5, 8))  # 大输入确保触发限幅

    def loss():
        y = m.forward(x)
        return float((y ** 2).sum())

    y = m.forward(x)
    m.backward(2.0 * y)
    ana = {"Wg": m.Wg.grad.copy(), "Wu": m.Wu.grad.copy(), "Wd": m.Wd.grad.copy()}
    for name in ("Wg", "Wu", "Wd"):
        arr = getattr(m, name).data
        idxs = rng.choice(arr.size, size=6, replace=False)
        num = _numgrad(loss, arr, idxs)
        ref = ana[name].flat[idxs]
        assert np.allclose(num, ref, rtol=2e-3, atol=1e-6), (name, num, ref)


def test_swiglu_clamp_off_equals_baseline():
    rng = np.random.default_rng(2)
    x = rng.normal(0, 1.0, (3, 4, 8))
    a = SwiGLU(8, 16, rng=np.random.default_rng(9))
    b = SwiGLU(8, 16, rng=np.random.default_rng(9), clamp_limit=1e9)
    assert np.allclose(a.forward(x), b.forward(x), atol=1e-12)


def _selflm_gradcheck(act_limit, keys=("l0.w1", "l1.w1", "l0.w2")):
    cfg = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32,
               max_seq=16, act_limit=act_limit)
    m = SelfLM(cfg, seed=11, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg)
    assert np.isfinite(loss)
    rng = np.random.default_rng(3)
    for key in keys:
        arr = m.params[key]
        idxs = rng.choice(arr.size, size=5, replace=False)

        def lf():
            return m.loss_and_grads(ids, tg)[0]

        num = _numgrad(lf, arr, idxs)
        ref = grads[key].flat[idxs]
        assert np.allclose(num, ref, rtol=2e-3, atol=1e-7), (key, num, ref)


def test_selflm_act_limit_gradcheck():
    # 小限幅值确保预激活越界、掩码路径被真实走到
    _selflm_gradcheck(0.02)


def test_selflm_act_limit_off_equals_baseline():
    cfg = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16)
    ids, tg = _batch()
    a = SelfLM(dict(cfg, act_limit=0.0), seed=11, dtype=np.float64)
    b = SelfLM(dict(cfg), seed=11, dtype=np.float64)
    la, _ = a.loss_and_grads(ids, tg)
    lb, _ = b.loss_and_grads(ids, tg)
    assert abs(la - lb) < 1e-12


LM_SMALL = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16,
                kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
                top_k_experts=2, expert_seg=2, bias_update_speed=0.0,
                mtp_depth=1, mtp_lambda=0.1, index_topk=0, index_heads=2, index_dim=4,
                index_kl_lambda=0.05, local_window=0, local_every=5, qk_norm=True)


def test_latent_moe_act_limit_gradcheck():
    cfg = dict(LM_SMALL, act_limit=0.02)
    m = LatentMoELM(cfg, seed=11, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg)
    assert np.isfinite(loss)
    rng = np.random.default_rng(3)
    for key in ("l0.e0.w1", "l0.s0.w1", "l1.e0.w1"):
        arr = m.params[key]
        idxs = rng.choice(arr.size, size=5, replace=False)

        def lf():
            return m.loss_and_grads(ids, tg)[0]

        num = _numgrad(lf, arr, idxs)
        ref = grads[key].flat[idxs]
        assert np.allclose(num, ref, rtol=2e-3, atol=1e-7), (key, num, ref)


def test_latent_moe_act_limit_off_equals_baseline():
    ids, tg = _batch()
    a = LatentMoELM(dict(LM_SMALL, act_limit=0.0), seed=11, dtype=np.float64)
    b = LatentMoELM(dict(LM_SMALL), seed=11, dtype=np.float64)
    la, _ = a.loss_and_grads(ids, tg)
    lb, _ = b.loss_and_grads(ids, tg)
    assert abs(la - lb) < 1e-12