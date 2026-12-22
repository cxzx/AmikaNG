"""混合后端训练封装回归测试：梯度累积、早停检查点、跨后端迁移与文本数据接入。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import HybridEngine, HybridTrainer
from amika_ng.selfmodel.hybrid_training import (make_text_batches, split_text_pairs)
from amika_ng.selfmodel.tokenizer import SelfTokenizer


def _engine(seed=5):
    return HybridEngine(backend="numpy_primary", vocab_size=8, d_model=8, num_layers=1,
                        num_heads=2, ffn_dim=12, max_seq=8, lr=2e-2,
                        weight_decay=0.0, seed=seed)


def test_gradient_accumulation_matches_full_batch_step():
    idx = np.array([[0, 1, 2, 3], [4, 5, 6, 7]])
    tgt = np.array([[1, 2, 3, 4], [5, 6, 7, 0]])
    a, b = _engine(11), _engine(11)
    full = a.train_step(idx, tgt, grad_clip=10.0)
    losses = []
    for i in range(2):
        losses.append(b.backward_step(idx[i:i + 1], tgt[i:i + 1]))
    info = b.apply_gradients(grad_clip=10.0, divisor=2)
    assert abs(full["loss"] - sum(losses) / 2) < 1e-9
    assert info["step"] == full["step"] == 1
    assert info["grad_norm"] < 10.0 and np.isfinite(info["grad_norm"])
    for (_, pa), (_, pb) in zip(a.model.parameters(), b.model.parameters()):
        assert np.allclose(pa.data, pb.data, atol=1e-10)


def test_trainer_checkpoint_early_stop_and_eval():
    idx = np.array([[0, 1, 2, 3, 4]])
    tgt = np.array([[1, 2, 3, 4, 5]])
    eng = _engine(7)
    with tempfile.TemporaryDirectory() as td:
        ckpt = str(Path(td) / "hybrid_train.npz")
        trainer = HybridTrainer(
            eng, [(idx, tgt), (idx, tgt)], [(idx, tgt)],
            grad_accum_steps=2, grad_clip=2.0, checkpoint_path=ckpt,
            early_stopping_patience=2, shuffle=True, restore_best=True, seed=3)
        res = trainer.train(epochs=8)
        assert res["backend"] == "numpy_primary"
        assert 1 <= res["best_epoch"] <= 8
        assert res["steps"] >= 1 and res["steps"] == eng.step
        assert len(res["epochs"]) == len({e["epoch"] for e in res["epochs"]})
        assert res["restored_best"] is True
        assert Path(ckpt).is_file()
        d = trainer.describe()
        assert d["grad_accum_steps"] == 2 and d["eval_batches"] == 1
        # 恢复检查点后继续可正常训练
        eng2 = HybridEngine.from_checkpoint(ckpt)
        trainer2 = HybridTrainer(eng2, [(idx, tgt)], checkpoint_path=ckpt, restore=True)
        res2 = trainer2.train(epochs=1)
        assert res2["steps"] == eng2.step == res["steps"] + 1
        assert res2["best_loss"] <= res["best_loss"] + 1e-9


def test_switch_backend_preserves_logits_and_step():
    idx = np.array([[0, 1, 2, 3]])
    eng = _engine(13)
    eng.train_step(idx, np.array([[1, 2, 3, 4]]))
    eng.model.eval()
    logits = eng.model.forward(idx)
    for name in ("torch_compat", "jax_compat", "numpy_primary"):
        other = eng.switch_backend(name, fallback=False)
        assert other.backend_name == name and other.step == eng.step
        other.model.eval()
        assert np.allclose(other.model.forward(idx), logits, atol=1e-12)
        assert np.allclose(other.model.forward(idx), logits, atol=1e-12)


def test_unsupported_backend_falls_back_or_raises():
    eng = HybridEngine(backend="tensorflow", fallback=True, vocab_size=8, d_model=8,
                       num_layers=1, num_heads=2, ffn_dim=12, max_seq=8)
    assert eng.backend_name == "numpy_primary"
    assert eng.describe()["backend"] == "numpy_primary"
    try:
        HybridEngine(backend="tensorflow", fallback=False, vocab_size=8, d_model=8,
                     num_layers=1, num_heads=2, ffn_dim=12, max_seq=8)
    except RuntimeError:
        pass
    else:
        # 只有安装了真实 tensorflow 时才可能走到适配器缺失分支；当前环境无该框架
        assert False, "不支持的后端在 fallback=False 时应显式报错"


def test_text_batches_and_trainer_from_unified_training_data():
    pairs = [(f"问题{i}", f"回答{i}") for i in range(8)]
    train_pairs, val_pairs = split_text_pairs(pairs, val_ratio=0.25, seed=2)
    assert len(train_pairs) == 6 and len(val_pairs) == 2
    assert {p for p in train_pairs} | {p for p in val_pairs} == set(pairs)
    assert split_text_pairs(pairs, val_ratio=0.25, seed=2) == (train_pairs, val_pairs)
    tok = SelfTokenizer()
    train_b = make_text_batches(train_pairs, tokenizer=tok, batch_size=2, max_seq=48)
    val_b = make_text_batches(val_pairs, tokenizer=tok, batch_size=2, max_seq=48)
    assert len(train_b) == 3 and len(val_b) == 1
    vocab = int(max(int(b[0].max()) for b in train_b + val_b)) + 1
    eng = HybridEngine(backend="numpy_primary", vocab_size=vocab, d_model=8, num_layers=1,
                       num_heads=2, ffn_dim=12, max_seq=48, lr=1e-2, weight_decay=0.0, seed=1)
    trainer = HybridTrainer(eng, train_b, val_b, grad_accum_steps=2, grad_clip=1.0)
    res = trainer.train(epochs=2)
    assert res["steps"] == 4
    assert len(res["step_logs"]) == 2 * 2
    assert res["latest_eval_loss"] is not None and np.isfinite(res["latest_eval_loss"])