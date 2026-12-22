"""块级 FP4 权重量化（clean-room 自研，借鉴 OCP MXFP4 / gpt-oss 思想）正确性测试。"""
from __future__ import annotations

import numpy as np
import pytest

from amika_ng.selfmodel import weight_quant as wq
from amika_ng.selfmodel.latent_moe import LatentMoELM

LM_SMALL = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16,
                kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
                top_k_experts=2, expert_seg=2, bias_update_speed=0.0,
                mtp_depth=1, mtp_lambda=0.1, index_topk=0, index_heads=2, index_dim=4,
                index_kl_lambda=0.05, local_window=0, local_every=5, qk_norm=True)


def test_roundtrip_error_small():
    rng = np.random.default_rng(0)
    w = rng.normal(0, 0.02, (64, 96))
    deq, info = wq.quantize_tensor(w)
    assert deq.shape == w.shape
    assert info["rel_rms_err"] < 0.15, info
    assert info["ratio"] > 7.0, info


def test_exact_on_grid_values():
    # 取 FP4 幅值表 ⊗ 2^3 的精确可表示值 → 往返应完全一致
    vals = np.array([0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0,
                     -0.0, -0.5, -1.0, -1.5, -2.0, -3.0, -4.0, -6.0]) * 8.0
    w = np.tile(vals, 2).reshape(1, 32)
    deq, _ = wq.quantize_tensor(w)
    assert np.allclose(deq, w, atol=0, rtol=0)


def test_handles_non_multiple_of_block_and_zeros():
    rng = np.random.default_rng(1)
    w = rng.normal(0, 1.0, (5, 37))          # 37 非 32 倍数，需补齐
    deq, info = wq.quantize_tensor(w)
    assert deq.shape == w.shape
    assert np.isfinite(deq).all()
    z = np.zeros((4, 64))
    dz, iz = wq.quantize_tensor(z)
    assert np.all(dz == 0.0) and iz["packed_bytes"] > 0


def test_scale_bound():
    rng = np.random.default_rng(2)
    w = rng.normal(0, 3.0, (8, 64))
    deq, _ = wq.quantize_tensor(w)
    # 每块反量化幅值不超过该块 amax 对应的 6*2^e（最多不超过 6 倍块最大值）
    blocks = deq.reshape(8, 2, 32)
    amax = np.max(np.abs(w.reshape(8, 2, 32)), axis=-1)
    assert np.all(np.max(np.abs(blocks), axis=-1) <= 6.0 * np.maximum(amax, 1e-12))


def _logits(m, ids):
    return m.forward(ids)


def test_latent_moe_weight_quant_wiring():
    ids = np.random.default_rng(7).integers(0, 24, (1, 6))
    m = LatentMoELM(dict(LM_SMALL), seed=11, dtype=np.float64)
    base = _logits(m, ids).copy()
    st = m.enable_weight_quant("fp4_block")
    summ = m.weight_quant_summary()
    assert summ["enabled"] and summ["ratio"] > 7.0
    assert summ["worst_rel_rms_err"] < 0.15
    assert len(st) == sum(1 for k in m.params if m._is_expert_weight_key(k))
    assert len(st) > 0 and all(k.endswith((".w1", ".w2")) for k in st)
    assert not any(k.endswith((".wq", ".wk", "wo", ".ln1")) for k in st)  # 只量化专家权重
    q_logits = _logits(m, ids).copy()
    assert np.isfinite(q_logits).all()
    # 量化后 logits 与全精度接近但不应逐位相同（确实走了量化权重）
    assert not np.allclose(q_logits, base)
    rel = np.linalg.norm(q_logits - base) / max(1e-12, np.linalg.norm(base))
    assert rel < 0.35, rel
    # 关闭后恢复全精度
    m.disable_weight_quant()
    assert np.allclose(_logits(m, ids), base)
    # 量化开启时训练前向被拒绝（防止静默不一致）
    m.enable_weight_quant("fp4_block")
    with pytest.raises(RuntimeError):
        m.loss_and_grads(ids, ids)
    m.disable_weight_quant()
    loss, _ = m.loss_and_grads(ids, ids)
    assert np.isfinite(loss)


def test_quantized_forward_equals_dequantized_params():
    ids = np.random.default_rng(3).integers(0, 24, (1, 6))
    m = LatentMoELM(dict(LM_SMALL), seed=11, dtype=np.float64)
    m.enable_weight_quant("fp4_block")
    q_logits = _logits(m, ids).copy()
    # 把量化后的权重写回 params（等价模型），前向应逐位一致
    m2 = LatentMoELM(dict(LM_SMALL), seed=11, dtype=np.float64, params=dict(m._wq_params))
    assert np.allclose(_logits(m2, ids), q_logits, atol=1e-12)


def test_invalid_mode_raises():
    m = LatentMoELM(dict(LM_SMALL), seed=11, dtype=np.float64)
    with pytest.raises(ValueError):
        m.enable_weight_quant("nope")