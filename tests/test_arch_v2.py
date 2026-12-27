"""arch_v2 的正确性证据：有限差分梯度校验 + KV 缓存等价性 + 写死部件的结构性断言。

架构 v2 没有开关，所以这里测的是"这版架构本身对不对"，不是"某个开关能不能开"。
"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import arch_v2  # noqa: E402
from amika_ng.selfmodel.arch_v2 import ArchLM, clip_grads, lr_at  # noqa: E402

TINY = {"vocab": 17, "d_model": 16, "n_layers": 2, "n_heads": 4, "d_ff": 16, "max_seq": 8}
SMALL = {"vocab": 31, "d_model": 24, "n_layers": 2, "n_heads": 4, "d_ff": 32, "max_seq": 12}


def _batch(seed=0, B=2, T=5, V=17):
    rng = np.random.default_rng(seed)
    return (rng.integers(0, V, size=(B, T)).astype(np.int64),
            rng.integers(0, V, size=(B, T)).astype(np.int64))


def _worst_rel_err(cfg, *, eps=1e-4):
    m = ArchLM(cfg, seed=7)
    ids, tgt = _batch(V=cfg["vocab"])
    # 梯度校验必须关掉 dropout（随机掩码会让数值差分变成噪声），即训练态的随机性单独测
    _, grads = m.loss_and_grads(ids, tgt, training=False)
    worst = 0.0
    for name, p in m.params.items():
        flat = p.reshape(-1)
        picks = np.linspace(0, flat.size - 1, min(5, flat.size)).astype(int)
        for idx in picks:
            old = flat[idx]
            flat[idx] = old + eps
            lp, _ = m.loss_and_grads(ids, tgt, training=False)
            flat[idx] = old - eps
            lm, _ = m.loss_and_grads(ids, tgt, training=False)
            flat[idx] = old
            num = (lp - lm) / (2 * eps)
            ana = float(grads[name].reshape(-1)[idx])
            worst = max(worst, abs(num - ana) / max(1.0, abs(num), abs(ana)))
    return worst


@pytest.mark.parametrize("cfg", [TINY, SMALL])
def test_gradients_match_finite_difference(cfg):
    worst = _worst_rel_err(cfg)
    assert worst < 2e-2, f"梯度与数值差分不符：最大相对误差 {worst:.4f}"


def test_architecture_is_hardwired():
    """四个部件必须写死：SwiGLU 门、GQA 1/2、权重共享、平滑+z-loss。"""
    m = ArchLM(TINY, seed=1)
    assert any(k.endswith("Wg") for k in m.params), "缺 SwiGLU 门控矩阵"
    assert m.cfg["n_kv_heads"] * arch_v2.GQA_GROUP == m.cfg["n_heads"]
    assert "out" not in m.params, "权重共享时不该有独立输出矩阵"
    assert arch_v2.LABEL_SMOOTHING > 0 and arch_v2.Z_LOSS > 0
    assert "SwiGLU" in m.summary()["architecture"]


def test_kv_cache_is_half_of_mha():
    """GQA 的 KV 缓存只有同规模 MHA 的一半。"""
    m = ArchLM({"vocab": 40, "d_model": 24, "n_layers": 2, "n_heads": 4, "d_ff": 32, "max_seq": 16})
    mha_bytes = m.cfg["n_layers"] * 2 * m.cfg["n_heads"] * m.cfg["head_dim"] * 4
    assert m.summary()["kv_bytes_per_token"] * 2 == mha_bytes


def test_kv_cache_matches_full_forward():
    m = ArchLM(TINY, seed=3)
    ids = np.array([[3, 4, 5, 6, 7]], dtype=np.int64)
    full = m.forward(ids)
    cache = m.new_cache(1)
    parts = [m.forward(ids[:, i:i + 1], cache=cache, start_pos=i)[0, 0] for i in range(ids.shape[1])]
    inc = np.stack(parts)[None, :, :]
    assert np.allclose(full, inc, atol=1e-4), float(np.abs(full - inc).max())


def test_dropout_only_in_training():
    m = ArchLM(TINY, seed=13)
    ids, _ = _batch()
    a = m.forward(ids)
    b = m.forward(ids)
    assert np.allclose(a, b), "推理态必须完全确定"
    c = m.forward(ids, training=True)
    d = m.forward(ids, training=True)
    assert not np.allclose(c, d), "训练态应带随机性（dropout 生效）"


def test_lr_schedule_shapes():
    vals = [lr_at(s, 100, 1e-3, warmup=10, min_ratio=0.1) for s in (0, 5, 9, 50, 99)]
    assert vals[0] < vals[1] < vals[2] <= 1e-3
    assert vals[2] > vals[3] > vals[4]
    assert abs(vals[-1] - 1e-4) < 2e-4


def test_clip_grads_bounds_norm():
    grads = {"a": np.full((4,), 3.0, dtype=np.float32)}
    assert clip_grads(grads, 1.0) > 1.0
    assert abs(float(np.linalg.norm(grads["a"])) - 1.0) < 1e-5


def test_save_load_roundtrip(tmp_path):
    m = ArchLM(TINY, seed=5)
    ids = np.array([[1, 2, 3, 4]], dtype=np.int64)
    before = m.forward(ids)
    m.save(tmp_path / "store")
    back = ArchLM.load(tmp_path / "store")
    assert back.n_params == m.n_params
    assert np.allclose(before, back.forward(ids), atol=1e-6)


def test_generate_is_deterministic_at_zero_temperature():
    m = ArchLM(TINY, seed=9)
    a = m.generate([1, 2, 3], max_new_tokens=6, temperature=0.0)
    b = m.generate([1, 2, 3], max_new_tokens=6, temperature=0.0)
    assert a == b, "temperature<=0 必须真贪心（可复现）"