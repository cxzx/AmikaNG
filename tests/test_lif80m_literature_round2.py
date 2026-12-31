# -*- coding: utf-8 -*-
"""80M LIF 第二轮文献改进回归测试（干净自研实现）。

覆盖：ATan/Boxcar/TrSG 替代梯度、MP-Init 膜电位初始化、LIF 初始化分散、
AuxCE 深监督、spike 角色统计、npz 新旧兼容、全序列覆盖评估、WSD 调度与
训练脚本 CPU 冒烟。
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _tiny(**kw):
    sp = _load(ROOT / "experiments" / "spiking_transformer.py", f"test_spiking_r2_{abs(hash(str(kw))) % 100000}")
    base = dict(V=32, d=16, L=2, ff=32, heads=4, max_seq=16)
    base.update(kw)
    return sp, sp.SpikingLM(**base)


def test_mp_init_uses_running_mean_and_does_not_update_in_eval():
    sp = _load(ROOT / "experiments" / "spiking_transformer.py", "test_spiking_r2_mpinit")
    lif = sp.LIFSpikeRate(steps=4, decay=0.8, threshold=0.06, learnable=False,
                          mp_init=True, mp_momentum=0.5)
    x = torch.full((2, 3), 0.02)
    y0 = lif(x)
    assert float(y0.max()) == 0.0
    assert float(lif.mp_mean) > 0.0  # 训练前向更新 running mean
    mean1 = float(lif.mp_mean)
    lif.eval()
    with torch.no_grad():
        y1 = lif(x)
        mean2 = float(lif.mp_mean)
    assert mean2 == pytest.approx(mean1)
    assert float(y1.max()) == pytest.approx(0.25)


def test_init_spread_makes_lif_parameters_distinct_and_bounded():
    sp, m = _tiny(learnable_lif=True, lif_decay=0.8, lif_threshold=0.15,
                  attn_threshold=2.0, neuron_init_spread=0.25,
                  neuron_init_seed=7)
    decays, thrs = [], []
    for b in m.blocks:
        for role, lif in b._lif_modules().items():
            decays.append(float(torch.sigmoid(lif.logit_decay).detach()))
            thrs.append(float(torch.exp(lif.log_threshold).detach()))
            assert 0.6 <= decays[-1] <= 0.95
            if role == "attn":
                assert 1.5 <= thrs[-1] <= 2.5
            else:
                assert 0.1125 <= thrs[-1] <= 0.1875
    assert len(set(round(x, 6) for x in decays)) > 1
    assert len(set(round(x, 6) for x in thrs)) > 1


@pytest.mark.parametrize("surrogate", ["sigmoid", "trsg", "atan", "boxcar"])
def test_surrogate_modes_have_finite_gradients(surrogate):
    torch.manual_seed(11)
    sp, m = _tiny(learnable_lif=True, surrogate=surrogate,
                  attn_threshold=2.0, residual_centering=True,
                  surrogate_kappa=1.0, surrogate_width=1.0)
    ids = torch.randint(0, 32, (2, 6))
    logits, aux = m.forward_aux(ids)
    assert len(aux) == 1
    loss = logits.pow(2).mean() + aux[0].pow(2).mean()
    loss.backward()
    grads = [p.grad for p in m.parameters() if p.grad is not None]
    assert grads and all(torch.isfinite(g).all() for g in grads)
    neuron_grads = [p.grad for n, p in m.named_parameters()
                    if n.endswith("logit_decay") or n.endswith("log_threshold")]
    assert all(g is not None and torch.isfinite(g).all() for g in neuron_grads)


def test_aux_ce_gradients_reach_first_block():
    torch.manual_seed(5)
    sp, m = _tiny(L=3, learnable_lif=True, attn_threshold=2.0)
    ids = torch.randint(0, 32, (2, 6))
    logits, aux = m.forward_aux(ids)
    assert len(aux) == 2
    assert tuple(aux[0].shape) == tuple(logits.shape)
    (aux[0].pow(2).mean()).backward()
    g = m.blocks[0].wq.weight.grad
    assert g is not None and torch.isfinite(g).all() and float(g.abs().sum()) > 0.0


def test_stat_recording_can_be_disabled_and_reports_roles():
    sp, m = _tiny(L=2, learnable_lif=True, attn_threshold=2.0)
    m.set_stat_recording(False)
    m.train()
    _ = m(torch.randint(0, 32, (2, 6)))
    assert float(m.spike_stats()["mean_firing_rate"]) == 0.0
    m.eval()
    with torch.no_grad():
        _ = m(torch.randint(0, 32, (2, 6)))
    st = m.spike_stats()
    assert st["lif_layers"] == 12
    assert set(st["by_role"].keys()) == {"qkv", "q", "k", "v", "attn", "ff"}
    assert "attn_zero_row_frac" in st
    assert 0.0 <= st["mean_firing_rate"] <= 1.0


def test_npz_roundtrip_with_new_fields(tmp_path):
    torch.manual_seed(9)
    sp, m = _tiny(learnable_lif=True, surrogate="atan", mp_init=True,
                  mp_momentum=0.8, neuron_init_spread=0.2,
                  attn_threshold=2.0, residual_centering=True)
    _ = m(torch.randint(0, 32, (2, 6)))  # 让 mp_mean 非零
    out = tmp_path / "lif_r2.npz"
    m.export_npz(out)
    z = np.load(str(out), allow_pickle=False)
    assert "l0.lif.qkv.mp_mean" in z.files
    assert "l1.lif.attn.logit_decay" in z.files
    rt = sp.SpikingLM.from_npz(out)
    assert rt.cfg["surrogate"] == "atan"
    assert rt.cfg["mp_init"] is True
    assert rt.cfg["mp_momentum"] == pytest.approx(0.8)
    assert rt.cfg["neuron_init_spread"] == pytest.approx(0.2)
    for b, rb in zip(m.blocks, rt.blocks):
        for role, lif in b._lif_modules().items():
            rlif = rb._lif_modules()[role]
            assert float(rlif.mp_mean) == pytest.approx(float(lif.mp_mean))
            assert float(rlif.logit_decay) == pytest.approx(float(lif.logit_decay))
    ids = torch.tensor([[1, 2, 3, 4, 5]])
    m.eval(); rt.eval()
    with torch.no_grad():
        y1 = m(ids)
        y2 = rt(ids)
    assert float((y1 - y2).abs().max()) < 1e-5


def test_old_npz_without_new_meta_or_mp_keys_loads_defaults(tmp_path):
    sp, m = _tiny()
    first = tmp_path / "new.npz"
    m.export_npz(first)
    z = np.load(str(first), allow_pickle=False)
    meta = json.loads(str(z["__meta__"].item()))
    for k in ("surrogate", "surrogate_kappa", "surrogate_width", "mp_init",
              "mp_momentum", "neuron_init_spread", "neuron_init_seed"):
        meta.pop(k, None)
    arrays = {k: z[k] for k in z.files if "mp_mean" not in k and k != "__meta__"}
    arrays["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
    old = tmp_path / "old.npz"
    np.savez_compressed(str(old), **arrays)
    rt = sp.SpikingLM.from_npz(old)
    assert rt.cfg["surrogate"] == "sigmoid"
    assert rt.cfg["mp_init"] is False
    assert rt.cfg["neuron_init_spread"] == 0.0
    with torch.no_grad():
        y = rt(torch.tensor([[1, 2, 3]]))
    assert torch.isfinite(y).all()


def test_evaluate_covers_full_long_sequences_not_only_first_window():
    sp, m = _tiny(L=1, V=16, d=8, ff=16, heads=2, max_seq=16)
    trainer = _load(ROOT / "scripts" / "train_spiking_80m_colab.py", "test_train_lif_r2_eval")
    ids = np.zeros((2, 12), dtype=np.int64)
    tg = np.full((2, 12), -100, dtype=np.int64)
    ids[0, :10] = np.arange(1, 11) % 16
    tg[0, 2:10] = np.arange(2, 10) % 16  # 8 targets, first window [0:4] has 2
    ids[1, :5] = np.arange(1, 6) % 16
    tg[1, 2:5] = np.arange(2, 5) % 16   # 3 targets
    lens = np.array([10, 5], dtype=np.int64)
    val = trainer.evaluate(m, ids, tg, lens, np.array([0, 1]), seq=4, batch=2,
                           device=torch.device("cpu"), max_batches=2)
    assert val["val_tokens"] == 11  # 旧实现只覆盖前 4 token，会漏掉大部分目标
    assert val["val_windows"] == 5  # ceil(10/4)+ceil(5/4)
    assert val["val_pairs"] == 2
    assert "val_bits_per_token" in val and "val_perplexity" in val
    assert val["val_loss"] > 0 and math.isfinite(val["val_bits_per_token"])


def test_lr_schedules_wsd_and_cosine_endpoints():
    trainer = _load(ROOT / "scripts" / "train_spiking_80m_colab.py", "test_train_lif_r2_lr")
    lr, min_lr = 1e-3, 1e-4
    assert trainer.lr_at(0, 100, lr, min_lr, 10, "constant") == lr
    assert trainer.lr_at(0, 100, lr, min_lr, 10, "cosine") == pytest.approx(lr / 10)
    assert trainer.lr_at(100, 100, lr, min_lr, 10, "cosine") == pytest.approx(min_lr, rel=1e-6)
    assert trainer.lr_at(20, 100, lr, min_lr, 10, "wsd", 0.2) == pytest.approx(lr)
    assert trainer.lr_at(100, 100, lr, min_lr, 10, "wsd", 0.2) == pytest.approx(min_lr, rel=1e-6)
    mid = trainer.lr_at(85, 100, lr, min_lr, 10, "wsd", 0.2)
    assert min_lr < mid < lr


def test_make_batch_avoid_empty_windows():
    trainer = _load(ROOT / "scripts" / "train_spiking_80m_colab.py", "test_train_lif_r2_batch")
    ids = np.zeros((1, 20), dtype=np.int64)
    tg = np.full((1, 20), -100, dtype=np.int64)
    tg[0, 18:] = 5
    lens = np.array([20], dtype=np.int64)
    rng = np.random.default_rng(3)
    for _ in range(30):
        x, y = trainer.make_batch(ids, tg, lens, [0], seq=4, rng=rng, avoid_empty=True)
        assert bool((y != -100).any())


def test_train_script_cpu_smoke_with_all_new_features(tmp_path):
    sp, m = _tiny(L=2, V=32, d=16, ff=32, heads=4, max_seq=8,
                  learnable_lif=True, attn_threshold=2.0)
    weights = tmp_path / "tiny_lif.npz"
    m.export_npz(weights)

    npz = tmp_path / "tiny_data.npz"
    rng = np.random.default_rng(1)
    ids = rng.integers(0, 32, size=(8, 8), dtype=np.int16)
    tg = ids.copy()
    tg[:, :2] = -100
    lens = np.full(8, 8, dtype=np.int16)
    split = np.zeros(8, dtype=np.int8)
    split[6:] = 1
    np.savez(npz, ids=ids, tg=tg, lens=lens, split=split,
             source=np.zeros(8, dtype=np.int8), vocab_size=np.int64(32),
             max_seq=np.int64(8), end_id=np.int64(0))

    trainer = _load(ROOT / "scripts" / "train_spiking_80m_colab.py", "test_train_lif_r2_smoke")
    out_dir = tmp_path / "out"
    old_argv = sys.argv
    sys.argv = [
        "train_spiking_80m_colab.py", "--weights", str(weights), "--data", str(npz),
        "--out-dir", str(out_dir), "--steps", "2", "--batch", "2", "--seq", "8",
        "--eval-seq", "8", "--eval-batch", "1", "--eval-batches", "1",
        "--eval-every", "2", "--save-every", "2", "--log-every", "1",
        "--gate-acc", "1.01",
        "--lr", "0.001", "--min-lr", "0.0001", "--warmup", "1",
        "--lr-schedule", "wsd", "--surrogate", "atan", "--mp-init", "1",
        "--mp-momentum", "0.8", "--neuron-init-spread", "0.2",
        "--aux-ce-weight", "0.2", "--aux-ce-decay", "0.5",
        "--residual-centering", "1", "--amp", "0", "--seed", "7",
    ]
    try:
        rc = trainer.main()
    finally:
        sys.argv = old_argv
    assert rc == 0
    report = json.loads((out_dir / "training_report.json").read_text(encoding="utf-8"))
    assert report["mp_init"] is True
    assert report["surrogate"] == "atan"
    assert report["aux_ce_weight"] == pytest.approx(0.2)
    assert report["tokens_seen"] == 2 * 2 * 8
    assert report["supervised_tokens_seen"] == 2 * 2 * 6
    assert report["val"]["val_tokens"] > 0
    assert report["gate_pass"] is False
    assert (out_dir / "best_lif_80m.npz").exists()
    assert (out_dir / "latest_lif_80m.npz").exists()
