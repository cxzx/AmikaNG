"""LatentMoELM（clean-room 自研变体）正确性测试：有限差分梯度校验/均衡/稀疏/局部全局/存档。"""
from __future__ import annotations

import numpy as np
import pytest

from amika_ng.selfmodel.latent_moe import LatentMoELM

SMALL = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16,
             kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
             top_k_experts=2, expert_seg=2, bias_update_speed=0.0,
             mtp_depth=1, mtp_lambda=0.1, index_topk=0, index_heads=2, index_dim=4,
             index_kl_lambda=0.05, local_window=0, local_every=5, qk_norm=True)


def _batch(seed=7, B=1, T=6, V=24):
    rng = np.random.default_rng(seed)
    ids = rng.integers(0, V, (B, T))
    tg = rng.integers(0, V, (B, T))
    tg[:, -1] = -100
    return ids, tg


def _gradcheck(cfg, keys_sample=6, eps=1e-5, rtol=2e-3, atol=1e-7, seed=11, keys=None):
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
        n = arr.size
        idxs = rng.choice(n, size=min(keys_sample, n), replace=False)
        for i in idxs:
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
    assert checked > 50
    return m


def test_gradcheck_dense():
    _gradcheck(dict(SMALL))


def test_gradcheck_sparse_local_mtp2():
    cfg = dict(SMALL, index_topk=4, local_window=6, local_every=1, mtp_depth=2)
    # 选择掩码离散：lam=0 时全参数梯度校验；lam>0 时辅助损失只训练索引器，
    # 其目标分布停梯度，故仅对索引器参数做校验。
    _gradcheck(dict(cfg, index_kl_lambda=0.0), keys_sample=4, rtol=5e-3)
    idx_keys = {k for k in LatentMoELM(cfg).params if k.endswith(("wqi", "wki", "wwi"))}
    _gradcheck(cfg, keys_sample=6, rtol=5e-3, keys=idx_keys)


def test_gradcheck_no_qknorm_no_mtp():
    _gradcheck(dict(SMALL, qk_norm=False, mtp_depth=0))


def test_balance_bias_mechanics():
    m = LatentMoELM(dict(SMALL, bias_update_speed=0.05))
    m.last_load = np.array([10.0, 0.0, 0.0, 0.0])
    m.balance_step()
    assert m.expert_bias[0] < 0 and m.expert_bias[1] > 0
    assert abs(m.expert_bias.mean()) < 1e-12
    # 偏置只影响选择、不影响门控值：门控用原始 sigmoid 亲和度
    m2 = LatentMoELM(dict(SMALL))
    m2.expert_bias[:] = [5.0, -5.0, 0.0, 0.0]
    ids, tg = _batch()
    m2.loss_and_grads(ids, tg)  # 不报错且负载记录存在或已清零


def test_training_loss_decreases():
    m = LatentMoELM(dict(SMALL, bias_update_speed=0.01), seed=5)
    ids, tg = _batch(seed=5, B=2, T=8)
    first = None
    for step in range(40):
        loss, grads = m.loss_and_grads(ids, tg)
        if first is None:
            first = loss
        for k in m.params:
            m.params[k] -= 0.05 * grads[k]
    assert loss < first * 0.8


def test_kv_cache_smaller_than_dense():
    m = LatentMoELM(dict(SMALL))
    assert m.kv_cache_elems_per_token() < 2 * SMALL["d_model"]


def test_local_global_pattern():
    m = LatentMoELM(dict(SMALL, local_window=8, local_every=5, n_layers=6))
    flags = [m._attn_meta[f"l{i}."]["local"] for i in range(6)]
    assert flags == [True, True, True, True, True, False]
    assert m._attn_meta["l0."]["window"] == 8
    assert m._attn_meta["l5."]["window"] == 0


def test_mtp_chain_grads_flow_to_earlier_depth():
    m = LatentMoELM(dict(SMALL, mtp_depth=2), dtype=np.float64)
    ids, tg = _batch()
    _, grads = m.loss_and_grads(ids, tg)
    assert np.abs(grads["m0.wproj"]).sum() > 0   # 深度1 的梯度经因果链回传到深度0
    assert np.abs(grads["m1.wproj"]).sum() > 0


def test_save_load_generate(tmp_path):
    m = LatentMoELM(dict(SMALL), seed=9)
    p = tmp_path / "lm.npz"
    m.save(p, extra_meta={"tag": "t"})
    m2 = LatentMoELM.load(p)
    ids, _ = _batch()
    a = m.generate(ids[0], max_new_tokens=5, temperature=0.0)
    b = m2.generate(ids[0], max_new_tokens=5, temperature=0.0)
    assert a["new_ids"] == b["new_ids"]
    assert m2.meta["tag"] == "t"
    np.testing.assert_allclose(m.forward(ids), m2.forward(ids), rtol=1e-5, atol=1e-5)


def test_core_source_no_external_ml_literals():
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1] / "amika_ng" / "selfmodel" / "latent_moe.py"
    text = src.read_text(encoding="utf-8").lower()
    for bad in ("import torch", "from torch", "import transformers", "import tensorflow",
                "import jax", "from jax"):
        assert bad not in text