import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load_script(name):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_audit_detects_end_id_mismatch(tmp_path):
    mod = _load_script("audit_80m_data.py")
    tok = {"version": 1, "specials": ["<|end|>", "<|user|>", "<|assistant|>", "<|sys|>"], "merges": []}
    (tmp_path / "tokenizer.json").write_text(json.dumps(tok), encoding="utf-8")
    ids = np.zeros((2, 8), dtype=np.int16)
    ids[:, 0] = 5
    tg = np.full((2, 8), -100, dtype=np.int16)
    tg[:, 1] = 5
    lens = np.array([2, 2], dtype=np.int16)
    split = np.array([0, 1], dtype=np.int8)
    np.savez_compressed(tmp_path / "data.npz", ids=ids, tg=tg, lens=lens, split=split,
                        vocab_size=np.array(8), max_seq=np.array(8), end_id=np.array(2))
    r = mod.audit(tmp_path / "data.npz")
    assert r["end_id_in_data"] == 2
    assert r["end_id_expected"] == 0
    assert r["end_id_ok"] is False
    np.savez_compressed(tmp_path / "data.npz", ids=ids, tg=tg, lens=lens, split=split,
                        vocab_size=np.array(8), max_seq=np.array(8), end_id=np.array(0))
    r2 = mod.audit(tmp_path / "data.npz")
    assert r2["end_id_ok"] is True


def test_gate_uses_element_level_zero_fraction(tmp_path, monkeypatch):
    mod = _load_script("80m_gate.py")
    cfg = {"vocab_size": 8, "d_model": 4, "n_layers": 1, "n_heads": 2, "n_kv_heads": 1,
           "d_ff": 8, "max_seq": 8}
    shapes = mod.expected_shapes(cfg)
    params = {}
    rng = np.random.default_rng(0)
    for k, s in shapes.items():
        params[k] = rng.normal(0, 0.02, size=s).astype(np.float32)
    params["l0.wo"][::2, :] = 0.0  # 精确逐元素 50% 为零，但张量整体并非全零
    params["__meta__"] = np.array(json.dumps({
        "vocab_size": 8, "d_model": 4, "n_layers": 1, "n_heads": 2, "n_kv_heads": 1,
        "d_ff": 8, "max_seq": 8, "trained": True, "steps": 2000,
        "val_loss": 0.5, "token_acc": 0.9,
    }))
    path = tmp_path / "tiny.npz"
    np.savez_compressed(path, **params)
    total = int(sum(v.size for k, v in params.items() if k != "__meta__"))
    monkeypatch.setitem(mod.EXPECTED, "10m", {**cfg, "params": total})
    r = mod.evaluate(path, "10m")
    by_name = {c["name"]: c for c in r["checks"]}
    nz = by_name["nonzero_weight_fraction"]
    assert nz["ok"] is False
    assert "nonzero_params=" in nz["detail"]
    assert "zero_params=" in nz["detail"]
    assert r["pass"] is False
