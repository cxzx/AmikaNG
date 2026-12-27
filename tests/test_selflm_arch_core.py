"""主核 SelfLM 写死架构（SwiGLU + GQA + 标签平滑/z-loss）的结构与梯度回归。

这些断言防的是「有人把写死的架构又改回 MHA+GELU」或者「反向传播漏了门控支/分组归约」：
  * 结构：每层必须有 wg，wk/wv 的列数必须是 kv 头数×dh（Q 头的一半）；
  * 梯度：有限差分对 8 个参数各抽 4 个坐标，最大相对误差 < 2e-2；
  * 推理：KV 缓存逐 token 与整段前向等价（atol 1e-4），缓存字节数正好是 MHA 的一半；
  * 损失：标签平滑 + z-loss 必须让同一批数据的损失高于纯交叉熵（写进损失式，不是开关）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amika_ng.selfmodel import model as sm_model  # noqa: E402


def _cfg(**kw):
    base = {"vocab_size": 41, "d_model": 24, "n_layers": 2, "n_heads": 4, "d_ff": 32, "max_seq": 12}
    base.update(kw)
    return base


def test_structure_is_swiglu_gqa():
    m = sm_model.SelfLM(_cfg(), seed=7)
    assert m.cfg["n_kv_heads"] == m.cfg["n_heads"] // sm_model.GQA_GROUP
    kv = m.cfg["n_kv_heads"] * m.dh
    for li in range(m.cfg["n_layers"]):
        assert f"l{li}.wg" in m.params, "SwiGLU 门控支必须存在"
        assert m.params[f"l{li}.wk"].shape == (m.cfg["d_model"], kv)
        assert m.params[f"l{li}.wv"].shape == (m.cfg["d_model"], kv)


def test_finite_difference_gradients():
    m = sm_model.SelfLM(_cfg(), seed=11)
    rng = np.random.default_rng(0)
    ids = rng.integers(0, 41, size=(2, 6)).astype(np.int64)
    tgt = rng.integers(0, 41, size=(2, 6)).astype(np.int64)
    _, grads = m.loss_and_grads(ids, tgt)
    eps = 1e-4
    worst = 0.0
    for name, prm in m.params.items():
        flat = prm.reshape(-1)
        for idx in np.linspace(0, flat.size - 1, min(4, flat.size)).astype(int):
            old = float(flat[idx])
            flat[idx] = old + eps
            lp, _ = m.loss_and_grads(ids, tgt)
            flat[idx] = old - eps
            lm, _ = m.loss_and_grads(ids, tgt)
            flat[idx] = old
            num = (lp - lm) / (2 * eps)
            ana = float(grads[name].reshape(-1)[idx])
            worst = max(worst, abs(num - ana) / max(1.0, abs(num), abs(ana)))
    assert worst < 2e-2, f"梯度校验失败，最大相对误差 {worst:.4f}"


def test_kv_cache_equivalence_and_half_bytes():
    m = sm_model.SelfLM(_cfg(max_seq=16), seed=3)
    ids = np.array([[3, 4, 5, 6, 7]], dtype=np.int64)
    full = m.forward(ids)
    cache = m._new_cache(1)
    inc = np.stack([m.forward(ids[:, i:i + 1], cache=cache, start_pos=i)[0, 0]
                    for i in range(ids.shape[1])])[None]
    assert np.abs(full - inc).max() < 1e-4
    kv_elems = cache[0][0].size
    mha_elems = 1 * m.cfg["n_heads"] * m.cfg["max_seq"] * m.dh
    assert kv_elems * 2 == mha_elems, "GQA 的 K/V 缓存必须正好是 MHA 的一半"


def test_label_smoothing_and_zloss_raise_loss():
    m = sm_model.SelfLM(_cfg(), seed=5)
    rng = np.random.default_rng(1)
    ids = rng.integers(0, 41, size=(2, 6)).astype(np.int64)
    tgt = rng.integers(0, 41, size=(2, 6)).astype(np.int64)
    loss, _ = m.loss_and_grads(ids, tgt)
    logits = m.forward(ids)
    flat = logits[:, :-1].reshape(-1, 41)
    tv = tgt[:, 1:].reshape(-1)
    mx = flat.max(axis=1, keepdims=True)
    lse = np.log(np.exp(flat - mx).sum(axis=1)) + mx[:, 0]
    probs = np.exp(flat - lse[:, None])
    ce = float(np.mean(-np.log(np.maximum(probs[np.arange(tv.size), tv], 1e-12))))
    assert loss > ce, "平滑+z-loss 后的损失应高于纯交叉熵"
    assert sm_model.LABEL_SMOOTHING > 0 and sm_model.Z_LOSS > 0


def test_greedy_is_deterministic():
    m = sm_model.SelfLM(_cfg(), seed=9)
    ids = np.array([1, 2, 3], dtype=np.int64)
    a = m.generate(ids, max_new_tokens=5, temperature=0.0)
    b = m.generate(ids, max_new_tokens=5, temperature=0.0)
    assert a == b


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))