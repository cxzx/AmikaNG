# -*- coding: utf-8 -*-
"""P1 kit 本机 CPU 单测：前向/过拟合下降/断点续训等价/npz 互转。"""
import json
import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "p1"))

from model import P1Model  # noqa: E402
from convert import ckpt_to_npz, npz_to_ckpt  # noqa: E402
from train import parse_steps, CurriculumBatcher, curriculum_items  # noqa: E402

TINY = {"vocab": 96, "d_model": 32, "n_layers": 2, "n_heads": 2, "d_ff": 64, "max_seq": 32}


def _batch(seed=0, n=4, t=16):
    g = torch.Generator().manual_seed(seed)
    return torch.randint(4, 90, (n, t), generator=g)


def test_forward_shape_and_loss():
    m = P1Model(TINY)
    ids = _batch()
    logits, loss = m(ids, ids)
    assert logits.shape == (ids.size(0), ids.size(1), TINY["vocab"])
    assert torch.isfinite(loss)


def test_overfit_loss_decreases():
    torch.manual_seed(0)
    torch.set_num_threads(4)
    m = P1Model(TINY)
    opt = torch.optim.AdamW(m.parameters(), lr=3e-3)
    ids = _batch(seed=1)
    first = None
    for _ in range(40):
        opt.zero_grad()
        _, loss = m(ids, ids)
        loss.backward()
        opt.step()
        if first is None:
            first = loss.detach().item()
    assert loss.detach().item() < first * 0.6


def test_checkpoint_resume_equivalence(tmp_path):
    torch.manual_seed(7)
    m = P1Model(TINY)
    opt = torch.optim.AdamW(m.parameters(), lr=1e-3)
    ids = _batch(seed=2)
    losses_a = []
    for step in range(6):
        opt.zero_grad()
        _, loss = m(ids, ids)
        loss.backward()
        opt.step()
        losses_a.append(loss.detach().item())
        if step == 2:
            torch.save({"model": m.state_dict(), "opt": opt.state_dict(), "step": 3},
                       tmp_path / "mid.pt")
    # resume from step3 with fresh objects, same data order
    torch.manual_seed(7)
    m2 = P1Model(TINY)
    opt2 = torch.optim.AdamW(m2.parameters(), lr=1e-3)
    st = torch.load(tmp_path / "mid.pt", map_location="cpu")
    m2.load_state_dict(st["model"])
    opt2.load_state_dict(st["opt"])
    losses_b = []
    for step in range(3, 6):
        opt2.zero_grad()
        _, loss = m2(ids, ids)
        loss.backward()
        opt2.step()
        losses_b.append(loss.detach().item())
    assert losses_a[3:] == pytest.approx(losses_b, abs=1e-6)


def test_npz_roundtrip(tmp_path):
    torch.manual_seed(3)
    m = P1Model(TINY)
    ck = tmp_path / "m.pt"
    torch.save({"model": m.state_dict(), "config": TINY, "step": 1,
                "val_loss": 1.0, "gate_loss": 1.0}, ck)
    npz = tmp_path / "m.npz"
    meta = ckpt_to_npz(str(ck), str(npz))
    assert meta["config"]["d_model"] == 32
    back = tmp_path / "back.pt"
    npz_to_ckpt(str(npz), str(back))
    sd = torch.load(back, map_location="cpu")["model"]
    for k, v in m.state_dict().items():
        assert torch.allclose(sd[k], v, atol=1e-6)


def test_parse_steps_and_curriculum_replay_batcher():
    assert parse_steps("10, 5,5") == [5, 10]

    class _Enc:
        def __init__(self, ids):
            self.ids = ids

    class _Tok:
        def encode(self, text):
            return _Enc([(ord(c) % 60) + 1 for c in text])

        def token_to_id(self, token):
            return 0

    rows = [{"prompt": "a" * i, "response": "b" * i} for i in range(1, 7)]
    items = curriculum_items(rows, _Tok(), max_seq=32, stages=3)
    assert len(items) == 6
    assert {it["stage"] for it in items} == {0, 1, 2}
    batcher = CurriculumBatcher(items, batch_size=4, stages=3, replay_ratio=0.5, pad_id=0)
    early = batcher.batch(0, 100)
    late = batcher.batch(90, 100)
    assert early.shape[0] == 4 and late.shape[0] == 4
    assert int(early.max()) <= 60 and int(late.max()) <= 60


def test_eval_gate_file_is_jsonl():
    p = ROOT / "tools" / "p1" / "eval_gate.jsonl"
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) >= 10
    assert all(set(r) == {"prompt", "response"} for r in rows)