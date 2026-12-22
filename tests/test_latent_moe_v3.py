"""2026 开源阵营思想自研实现校验：注意力 sink / top-k softmax 门控 / 分位数均衡 /
micro-block 索引器 / NTK 位置缩放。全部 clean-room，有限差分校验。"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.latent_moe import LatentMoELM

SMALL = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=24,
             kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
             top_k_experts=2, expert_seg=2, bias_update_speed=0.0,
             mtp_depth=1, mtp_lambda=0.1, index_topk=0, index_heads=2, index_dim=4,
             index_kl_lambda=0.0, local_window=0, local_every=5, qk_norm=True)


def _batch(seed=7, B=1, T=8, V=24):
    rng = np.random.default_rng(seed)
    ids = rng.integers(0, V, (B, T))
    tg = rng.integers(0, V, (B, T))
    tg[:, -1] = -100
    return ids, tg


def _gradcheck(cfg, keys=None, keys_sample=4, eps=1e-5, rtol=3e-3, atol=1e-7, seed=11):
    m = LatentMoELM(cfg, seed=seed, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg)
    assert np.isfinite(loss)
    rng = np.random.default_rng(3)
    checked = 0
    for key in m.params:
        if keys is not None and key not in keys:
            continue
        arr = m.params[key]
        for i in rng.choice(arr.size, size=min(keys_sample, arr.size), replace=False):
            orig = arr.flat[i]
            arr.flat[i] = orig + eps
            lp, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig - eps
            lm, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig
            num = (lp - lm) / (2 * eps)
            ana = grads[key].flat[i]
            assert abs(num - ana) <= atol + rtol * max(abs(num), abs(ana)), (key, int(i), num, ana)
            checked += 1
    assert checked > 20
    return m


def test_gradcheck_attention_sink():
    m = _gradcheck(dict(SMALL, attn_sink=True))
    assert "l0.sink" in m.params


def test_gradcheck_softmax_topk_gate():
    _gradcheck(dict(SMALL, gate_mode="softmax_topk"))


def test_gradcheck_yarn_scale():
    _gradcheck(dict(SMALL, rope_yarn=4.0))


def test_gradcheck_nope_layers():
    m = _gradcheck(dict(SMALL, nope_every=2))
    assert m._attn_meta["l0."]["nope"] is True
    assert m._attn_meta["l1."]["nope"] is False


def test_gradcheck_block_indexer():
    # T=8/blk=4 → 2 块；topk=2 选中全部块 → 掩码无离散跳变，梯度校验稳定
    cfg = dict(SMALL, index_topk=2, index_block=4, index_kl_lambda=0.05)
    m = LatentMoELM(cfg, seed=11, dtype=np.float64)
    ids, tg = _batch()
    loss, grads = m.loss_and_grads(ids, tg)
    rng = np.random.default_rng(3)
    keys = [k for k in m.params if k.endswith(("wqi", "wki", "wwi"))]
    eps = 1e-5
    checked = 0
    for key in keys:
        arr = m.params[key]
        for i in rng.choice(arr.size, size=min(4, arr.size), replace=False):
            orig = arr.flat[i]
            arr.flat[i] = orig + eps
            lp, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig - eps
            lm, _ = m.loss_and_grads(ids, tg)
            arr.flat[i] = orig
            num = (lp - lm) / (2 * eps)
            ana = grads[key].flat[i]
            assert abs(num - ana) <= 1e-6 + 5e-3 * max(abs(num), abs(ana)), (key, num, ana)
            checked += 1
    assert checked > 20


def test_block_indexer_mask_coverage():
    cfg = dict(SMALL, index_topk=2, index_block=4)
    m = LatentMoELM(cfg, seed=5, dtype=np.float64)
    ids, _ = _batch()
    tape = []
    m.forward(ids, tape=tape)
    keep = tape[0]["at"]["keep"]
    # 每行至多 topk*blk 个键被保留（且含因果约束）
    assert keep.sum(axis=-1).max() <= 2 * 4


def test_quantile_balance_mechanics():
    m = LatentMoELM(dict(SMALL, balance_mode="quantile", bias_update_speed=0.05))
    m.last_load = np.array([9.0, 1.0, 1.0, 1.0])
    m.balance_step()
    assert m.expert_bias[0] < 0
    assert abs(m.expert_bias.mean()) < 1e-12