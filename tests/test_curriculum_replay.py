"""课程学习 + 防遗忘回放 + 成长快照（clean-room 自研）功能测试。"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel import train as T

BASE = dict(d_model=32, n_layers=1, n_heads=2, d_ff=64, max_seq=32)


def _cfg(steps=8, **tr):
    train = dict(steps=steps, batch=4, lr=0.003, seed=7, merges=60, use_extended_corpus=False)
    train.update(tr)
    return {"selfmodel": {"arch": "selflm", "model": dict(BASE), "train": train}}


def test_curriculum_replay_snapshots(tmp_path):
    s = T.train_from_config(_cfg(curriculum={"stages": 3}, replay_ratio=0.25,
                                 snapshot_steps=[4, 8]),
                            store_dir=str(tmp_path / "a"), fresh=True, verbose=False)
    assert s["curriculum"]["stages"] == 3
    assert s["curriculum"]["replay_batches"] > 0
    assert len(s["snapshots"]) == 2
    assert s["retention_pairs"] >= 4
    for sn in s["snapshots"]:
        assert (tmp_path / "a" / f"snap_{sn['step']}.npz").is_file()
        assert np.isfinite(sn["val_loss"]) and np.isfinite(sn["retention_loss"])
    m = T._load_any(s["snapshots"][0]["model_path"])
    assert m.n_params == s["params"]


def test_curriculum_deterministic(tmp_path):
    a = T.train_from_config(_cfg(curriculum={"stages": 3}, replay_ratio=0.25),
                            store_dir=str(tmp_path / "b"), fresh=True, verbose=False)
    b = T.train_from_config(_cfg(curriculum={"stages": 3}, replay_ratio=0.25),
                            store_dir=str(tmp_path / "c"), fresh=True, verbose=False)
    assert a["val_loss"] == b["val_loss"]


def test_default_off_no_snapshots(tmp_path):
    s = T.train_from_config(_cfg(), store_dir=str(tmp_path / "d"), fresh=True, verbose=False)
    assert s["snapshots"] == []
    assert s["curriculum"]["stages"] == 0
    assert s["curriculum"]["replay_batches"] == 0
