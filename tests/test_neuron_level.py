"""神经元级多模态原型测试：LIF 前向/近似反向、脉冲融合与读出。"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.neuron_level import (
    LIFConfig, LIFLayer, NeuronLevelMultimodalEncoder, NeuronLevelReadout,
    rate_encode, spiking_summary,
)


def test_lif_forward_shapes_sparsity_and_determinism():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(4, 6, 5))
    lif = LIFLayer(LIFConfig(steps=6, decay=0.8, threshold=0.4))
    s1, st1 = lif.forward(x)
    s2, st2 = lif.forward(x)
    assert s1.shape == x.shape and set(np.unique(s1)) <= {0.0, 1.0}
    assert np.array_equal(s1, s2) and st1["firing_rate"] == st2["firing_rate"]
    assert 0.0 <= st1["firing_rate"] <= 1.0 and st1["steps"] == 6


def test_lif_backward_is_finite_and_nonzero():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(3, 5, 4))
    lif = LIFLayer(LIFConfig(steps=5, threshold=0.4))
    s, _ = lif.forward(x)
    dx = lif.backward(rng.normal(size=s.shape))
    assert dx.shape == x.shape and np.isfinite(dx).all() and float(np.abs(dx).sum()) > 0


def test_rate_encode_shape_and_binary():
    x = np.linspace(0, 1, 24).reshape(3, 8)
    seq = rate_encode(x, steps=5, threshold=0.5, seed=7)
    assert seq.shape == (3, 5, 8) and set(np.unique(seq)) <= {0.0, 1.0}
    assert np.array_equal(seq, rate_encode(x, steps=5, threshold=0.5, seed=7))


def test_neuron_level_multimodal_encoder_fuses_modalities():
    rng = np.random.default_rng(2)
    enc = NeuronLevelMultimodalEncoder(d_model=12, config=LIFConfig(steps=4, threshold=0.4))
    out = enc.forward({"image": rng.normal(size=(6, 10)), "text": rng.normal(size=(6, 10))})
    assert out["spikes"].shape == (6, 4, 12)
    assert out["stats"]["modalities"] == ["image", "text"]
    assert 0.0 <= out["stats"]["firing_rate"] <= 1.0
    assert 0.0 <= out["stats"]["coactivation_ratio"] <= 1.0
    assert set(out["modality_spikes"]) == {"image", "text"}


def test_neuron_level_readout_learns_separable_task():
    rng = np.random.default_rng(3)
    x = rng.normal(size=(120, 2))
    y = (x[:, 0] + x[:, 1] > 0).astype(int)
    r = NeuronLevelReadout(2).fit(x, y, epochs=120)
    assert r.accuracy(x, y) >= 0.9
    assert r.loss_history[-1] < r.loss_history[0]


def test_spiking_summary_is_honest():
    s = spiking_summary()
    assert s["ok"] and s["engine"] == "amika-neuron-level-lif"
    assert "未完成" in s["honesty"]
