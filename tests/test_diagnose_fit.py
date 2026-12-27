"""超模训练诊断的判据测试（对应《从零开始写大模型》第 11 章经验值）。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("diagnose_fit", ROOT / "scripts" / "diagnose_fit.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["diagnose_fit"] = mod
    spec.loader.exec_module(mod)
    return mod


df = _load()


def test_hyper_head_dim_ok_for_current_supermodel():
    out = df.check_hyper({"d_model": 192, "n_heads": 6, "d_ff": 480, "max_seq": 192, "vocab_size": 860})
    by = {h["item"]: h for h in out}
    assert by["单头维度 d_model/n_heads"]["level"] == "ok"
    assert by["前馈倍率 d_ff/d_model"]["level"] == "ok"
    assert by["上下文 max_seq"]["level"] == "ok"
    assert by["词表 vocab_size"]["level"] == "warn"   # 860 字符级词表必须报 warn


def test_hyper_warns_on_narrow_head_and_small_ctx():
    out = df.check_hyper({"d_model": 160, "n_heads": 8, "d_ff": 100, "max_seq": 64, "vocab_size": 8192})
    by = {h["item"]: h for h in out}
    assert by["单头维度 d_model/n_heads"]["value"] == 20
    assert by["单头维度 d_model/n_heads"]["level"] == "warn"
    assert by["前馈倍率 d_ff/d_model"]["level"] == "warn"
    assert by["上下文 max_seq"]["level"] == "warn"
    assert by["词表 vocab_size"]["level"] == "ok"


def test_fit_underfit_when_both_high():
    r = df.check_fit({"train_loss": 3.49, "val_loss": 3.67})
    assert r["level"] == "underfit"
    assert r["gap"] == 0.18


def test_fit_overfit_when_gap_large():
    r = df.check_fit({"train_loss": 0.20, "val_loss": 1.40})
    assert r["level"] == "overfit"


def test_fit_ok_when_gap_small_and_val_low():
    r = df.check_fit({"train_loss": 0.40, "val_loss": 0.45})
    assert r["level"] == "ok"


def test_fit_unknown_without_losses():
    assert df.check_fit({})["level"] == "unknown"