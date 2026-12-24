"""断点续训回归测试（T150）。

核心断言：从第 5 步续训 5 步后
- steps_total 累加到 10（不是从 0 重来）
- meta 里带 optimizer / rng_state / train_config，能复原同一次训练
- 优化器步数与参数更新接得上（权重确实变了，loss 有限）
- 形状对不上时整份状态不接（防"假续训"）
"""
from __future__ import annotations

import json

import numpy as np

from amika_ng.selfmodel import train as train_mod
from amika_ng.selfmodel.model import AdamW


def _tiny_store(tmp_path):
    return str(tmp_path)


def test_resume_continues_steps_and_state(tmp_path):
    store = _tiny_store(tmp_path)
    cfg = {"selfmodel": {"train": {"steps": 5, "batch": 4, "lr": 2e-3, "warmup": 1,
                                  "log_every": 5, "val_every": 5, "seed": 1234}}}

    first = train_mod.train_from_config(cfg, store_dir=store, verbose=False)
    assert first["steps_total"] == 5

    meta_path = tmp_path / train_mod.META_FILE
    meta1 = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta1["optimizer"]["step"] == 5
    assert (tmp_path / train_mod.OPT_STATE_FILE).is_file()
    assert isinstance(meta1.get("rng_state"), dict)
    assert meta1["train_config"]["steps"] == 5
    w1 = np.load(tmp_path / train_mod.MODEL_FILE)["wte"].copy()

    second = train_mod.train_from_config(cfg, store_dir=store, verbose=False, resume=True)
    assert second["steps_total"] == 10, second["steps_total"]

    meta2 = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta2["resumed_from"] == 5, meta2["resumed_from"]
    assert meta2["optimizer"]["step"] == 10, meta2["optimizer"]["step"]
    assert np.isfinite(second["val_loss"])
    assert second["elapsed_s"] >= 0

    w2 = np.load(tmp_path / train_mod.MODEL_FILE)["wte"]
    assert w2.shape == w1.shape
    assert not np.allclose(w1, w2), "续训后权重没有变化，说明梯度/优化器没有真正接上"


def test_resume_without_state_falls_back_to_fresh(tmp_path):
    """没有 optimizer.npz 时 resume=True 不能报错，退化成正常训练并从 0 计步。"""
    store = _tiny_store(tmp_path)
    cfg = {"selfmodel": {"train": {"steps": 2, "batch": 4, "log_every": 2, "val_every": 2,
                                  "seed": 7}}}
    out = train_mod.train_from_config(cfg, store_dir=store, verbose=False, resume=True)
    assert out["steps_total"] == 2
    meta = json.loads((tmp_path / train_mod.META_FILE).read_text(encoding="utf-8"))
    assert meta["resumed_from"] == 0
    assert meta["optimizer"]["step"] == 2


def test_optimizer_state_shape_mismatch_is_rejected():
    params_a = {"w": np.zeros((3, 2), dtype=np.float32)}
    params_b = {"w": np.zeros((4, 2), dtype=np.float32)}
    a = AdamW(params_a)
    a.m["w"][...] = 0.5
    a.v["w"][...] = 0.25
    a.t = 9
    state = a.state_dict()

    b = AdamW(params_b)
    assert b.load_state_dict(state) is False
    assert b.t == 0
    assert not b.m["w"].any()

    c = AdamW(params_a)
    assert c.load_state_dict(state) is True
    assert c.t == 9
    assert np.allclose(c.m["w"], 0.5)
    assert np.allclose(c.v["w"], 0.25)
