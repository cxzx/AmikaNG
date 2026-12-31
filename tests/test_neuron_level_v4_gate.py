"""11类模态神经元级对照门禁脚本测试（受控合成数据）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_script():
    p = Path(__file__).resolve().parents[1] / "scripts" / "neuron_level_v4_gate.py"
    spec = importlib.util.spec_from_file_location("neuron_level_v4_gate", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_v4_eleven_modalities_gate_passes_and_is_honest():
    mod = _load_script()
    rep = mod.run_gate(per_class=8, seed=123)
    assert rep["total"] == 11 and len(rep["modalities"]) == 11
    assert rep["gate_pass"] is True and rep["passed"] == 11
    assert rep["mean_acc_gap"] >= -0.05
    assert rep["mean_distill_retention"] >= 0.95
    assert 0.02 <= rep["mean_firing_rate"] <= 0.60
    assert "受控合成" in rep["honesty"]
