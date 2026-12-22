"""多模态轻量投影路径（encoder-free / pixel-unshuffle / token 档位 / chunk 音频）正确性测试。

clean-room 自研实现的有限差分校验与接线冒烟，不依赖任何第三方源码。
"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.mm_lite import (ChunkProjectorAudio, PatchProjectorVision,
                                        choose_grid, pixel_shuffle, pixel_unshuffle,
                                        pool_grid, pool_grid_backward)
from amika_ng.selfmodel.multimodal_core import (MultimodalTransformerLM,
                                                load_multimodal_checkpoint,
                                                save_multimodal_checkpoint)


def test_unshuffle_roundtrip():
    x = np.random.default_rng(0).normal(size=(2, 8, 6, 3))
    u = pixel_unshuffle(x, 2)
    assert u.shape == (2, 4, 3, 12)
    assert np.allclose(pixel_shuffle(u, 2), x)


def test_pool_grid_gradcheck():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(1, 6, 6, 2))
    dout = rng.normal(size=(1, 3, 3, 2))
    dx = pool_grid_backward(dout, x.shape, 3, 3)
    eps = 1e-6
    for idx in [(0, 0, 0, 0), (0, 2, 3, 1), (0, 5, 5, 0)]:
        xp = x.copy(); xp[idx] += eps
        xm = x.copy(); xm[idx] -= eps
        num = float(((pool_grid(xp, 3, 3) - pool_grid(xm, 3, 3)) * dout).sum() / (2 * eps))
        assert abs(num - dx[idx]) <= 1e-7 + 1e-4 * abs(num)


def test_choose_grid_budget():
    assert choose_grid(8, 8, 64) == (8, 8)
    gh, gw = choose_grid(8, 8, 10)
    assert gh * gw <= 10


def _proj_gradcheck(proj, x, keys_sample=6):
    rng = np.random.default_rng(2)
    wt = rng.normal(size=proj.forward(x).shape)
    for _, p in proj.local_parameters():
        p.grad[...] = 0.0
    out = proj.forward(x)
    proj.backward(wt)
    ana = {name: p.grad.copy() for name, p in proj.local_parameters()}
    eps = 1e-6
    checked = 0
    for name, p in proj.local_parameters():
        for i in rng.choice(p.data.size, size=min(keys_sample, p.data.size), replace=False):
            orig = p.data.flat[i]
            p.data.flat[i] = orig + eps
            lp = float((proj.forward(x) * wt).sum())
            p.data.flat[i] = orig - eps
            lm = float((proj.forward(x) * wt).sum())
            p.data.flat[i] = orig
            num = (lp - lm) / (2 * eps)
            a = float(ana[name].flat[i])
            assert abs(num - a) <= 1e-7 + 2e-3 * max(abs(num), abs(a)), (name, int(i), num, a)
            checked += 1
    assert checked > 10


def test_vision_projector_gradcheck():
    proj = PatchProjectorVision(3, 8, unshuffle=2, max_tokens=9, rng=np.random.default_rng(3))
    x = np.random.default_rng(4).normal(size=(1, 8, 8, 3))
    out = proj.forward(x)
    assert out.shape == (1, 8, 8)  # 4x4=16 -> 档位减半到 2x4=8（<=9 预算）
    _proj_gradcheck(proj, x)


def test_audio_projector_gradcheck():
    proj = ChunkProjectorAudio(1, 8, chunk=16, rng=np.random.default_rng(5))
    x = np.random.default_rng(6).normal(size=(1, 64, 1))
    out = proj.forward(x)
    assert out.shape == (1, 4, 8)
    _proj_gradcheck(proj, x)


def _small_mm(encoder_free):
    return MultimodalTransformerLM(vocab_size=32, d_model=16, num_layers=1, num_heads=2,
                                   ffn_dim=32, max_seq=64, max_image_tokens=16,
                                   max_audio_tokens=8, image_channels=3, audio_channels=1,
                                   encoder_free=encoder_free, patch_unshuffle=2,
                                   audio_chunk=8, rng=np.random.default_rng(7))


def test_encoder_free_forward_backward_and_params():
    m = _small_mm(True)
    names = {n for n, _ in m.parameters()}
    assert any("proj_W" in n for n in names)
    img = np.random.default_rng(8).normal(size=(1, 8, 8, 3))
    aud = np.random.default_rng(9).normal(size=(1, 32, 1))
    logits = m.forward(text_ids=np.array([[1, 2, 3]]), image=img, audio=aud)
    assert logits.shape[0] == 1 and np.isfinite(logits).all()
    m.backward(np.ones_like(logits) / logits.size)
    g = {n: p.grad for n, p in m.parameters()}
    assert any(np.abs(v).sum() > 0 for n, v in g.items() if "proj_W" in n)


def test_encoder_free_checkpoint_roundtrip(tmp_path):
    m = _small_mm(True)
    path = str(tmp_path / "mm.npz")
    save_multimodal_checkpoint(path, m)
    m2, meta = load_multimodal_checkpoint(path)
    assert m2.encoder_free is True
    img = np.random.default_rng(8).normal(size=(1, 8, 8, 3))
    a = m.forward(text_ids=np.array([[1, 2]]), image=img)
    b = m2.forward(text_ids=np.array([[1, 2]]), image=img)
    assert np.allclose(a, b)


def test_legacy_encoder_path_unchanged():
    m = _small_mm(False)
    img = np.random.default_rng(8).normal(size=(1, 8, 8, 3))
    logits = m.forward(text_ids=np.array([[1, 2]]), image=img)
    assert np.isfinite(logits).all()