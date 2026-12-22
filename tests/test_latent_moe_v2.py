"""latent_moe 第二代思想（跨层共享 KV / p-RoPE / 模态均衡 / 量化 KV / 投机解码）正确性测试。

全部为 clean-room 自研实现的有限差分校验与等价性校验，不依赖任何第三方源码。
"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.latent_moe import LatentMoELM

SMALL = dict(vocab_size=24, d_model=16, n_layers=4, n_heads=2, d_ff=32, max_seq=24,
             kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
             top_k_experts=2, expert_seg=2, bias_update_speed=0.0,
             mtp_depth=1, mtp_lambda=0.1, index_topk=0, index_heads=2, index_dim=4,
             index_kl_lambda=0.0, local_window=0, local_every=5, qk_norm=True)


def _batch(seed=7, B=1, T=6, V=24):
    rng = np.random.default_rng(seed)
    ids = rng.integers(0, V, (B, T))
    tg = rng.integers(0, V, (B, T))
    tg[:, -1] = -100
    return ids, tg


def _gradcheck(cfg, keys_sample=4, eps=1e-5, rtol=3e-3, atol=1e-7, seed=11,
               modality_ids=None, min_checked=40):
    m = LatentMoELM(cfg, seed=seed, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg, modality_ids=modality_ids)
    assert np.isfinite(loss)
    rng = np.random.default_rng(3)
    checked = 0
    for key in m.params:
        arr = m.params[key]
        idxs = rng.choice(arr.size, size=min(keys_sample, arr.size), replace=False)
        for i in idxs:
            orig = arr.flat[i]
            arr.flat[i] = orig + eps
            lp, _ = m.loss_and_grads(ids, tg, modality_ids=modality_ids)
            arr.flat[i] = orig - eps
            lm, _ = m.loss_and_grads(ids, tg, modality_ids=modality_ids)
            arr.flat[i] = orig
            num = (lp - lm) / (2 * eps)
            ana = grads[key].flat[i]
            assert abs(num - ana) <= atol + rtol * max(abs(num), abs(ana)), (key, int(i), num, ana)
            checked += 1
    assert checked >= min_checked
    return m


def test_gradcheck_kv_share_group():
    m = _gradcheck(dict(SMALL, kv_share_group=2))
    # 4 层 / 组宽 2 → 只有 2 个组长拥有共享 KV
    assert len(m._shared_kv) == 2


def test_gradcheck_kv_share_sparse_indexer():
    cfg = dict(SMALL, kv_share_group=2, index_topk=4, index_kl_lambda=0.05)
    m = LatentMoELM(cfg, seed=11, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg)
    rng = np.random.default_rng(3)
    keys = [k for k in m.params if k.endswith(("wqi", "wki", "wwi"))]
    eps = 1e-5
    for key in keys:
        arr = m.params[key]
        for i in rng.choice(arr.size, size=min(3, arr.size), replace=False):
            orig = arr.flat[i]
            arr.flat[i] = orig + eps
            lp, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig - eps
            lm, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig
            num = (lp - lm) / (2 * eps)
            ana = grads[key].flat[i]
            assert abs(num - ana) <= 1e-7 + 5e-3 * max(abs(num), abs(ana)), (key, num, ana)


def test_gradcheck_partial_rope():
    _gradcheck(dict(SMALL, local_window=6, local_every=1, rope_partial=0.25))


def test_gradcheck_modality_balance():
    mods = np.array([[0, 0, 1, 1, 2, 2]])
    m = _gradcheck(dict(SMALL, modality_balance=True), modality_ids=mods)
    assert m.expert_bias.shape == (3, SMALL["n_routed_experts"])


def test_modality_balance_step_per_modality():
    m = LatentMoELM(dict(SMALL, modality_balance=True, bias_update_speed=0.05))
    m.last_load = np.array([[8.0, 0, 0, 0], [0, 8.0, 0, 0], [0, 0, 0, 0]])
    m.balance_step()
    assert m.expert_bias[0, 0] < 0 and m.expert_bias[1, 1] < 0
    assert np.allclose(m.expert_bias[2], 0.0)  # 无样本模态不动
    assert abs(m.expert_bias[0].mean()) < 1e-12


def test_kv_cache_quant_memory_and_finiteness():
    base = LatentMoELM(dict(SMALL), seed=5)
    q8 = LatentMoELM(dict(SMALL, cache_bits=8), seed=5)
    q4 = LatentMoELM(dict(SMALL, cache_bits=4), seed=5)
    prompt = [1, 2, 3, 4]
    r0 = base.generate(prompt, max_new_tokens=8)
    r8 = q8.generate(prompt, max_new_tokens=8)
    r4 = q4.generate(prompt, max_new_tokens=8)
    assert all(np.isfinite(r["new_ids"]).all() for r in (r0, r8, r4))

    def cache_bytes(m):
        tot = 0
        for cl, kr in m._new_cache(1):
            for c in (cl, kr):
                if isinstance(c, tuple):
                    tot += c[0].nbytes + c[1].nbytes
                else:
                    tot += c.nbytes
        return tot

    b0, b8, b4 = cache_bytes(base), cache_bytes(q8), cache_bytes(q4)
    assert b8 < b0 * 0.45 and b4 < b0 * 0.35


def test_speculative_matches_greedy():
    cfg = dict(SMALL, mtp_depth=2, mtp_lambda=0.0)
    m = LatentMoELM(cfg, seed=9)
    prompt = [3, 1, 4, 1, 5]
    g = m.generate(prompt, max_new_tokens=12)
    s = m.generate_speculative(prompt, max_new_tokens=12)
    assert g["new_ids"] == s["new_ids"]
    assert s["spec_stats"]["verify_forwards"] < len(s["new_ids"])


def test_speculative_no_mtp_fallback():
    m = LatentMoELM(dict(SMALL, mtp_depth=0), seed=9)
    g = m.generate([2, 2], max_new_tokens=6)
    s = m.generate_speculative([2, 2], max_new_tokens=6)
    assert g["new_ids"] == s["new_ids"]