import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "output" / "neuron_real_gate.json"
WEIGHTS = ROOT / "output" / "neuron_level_real.pt"


def test_real_data_gate_report():
    data = json.loads(REPORT.read_text(encoding="utf-8"))
    assert data["gate_pass"] is True
    assert data["passed"] == data["total"] == 11
    assert len(data["rows"]) == 11
    assert WEIGHTS.exists() and WEIGHTS.stat().st_size > 1_000_000
    for row in data["rows"]:
        assert row["gate_pass"] is True, row
        assert row["acc_gap_vs_teacher"] >= -0.05, row
        assert 0.02 <= row["firing_rate"] <= 0.60, row
        assert row["distill_retention_vs_teacher"] >= 0.85, row
        assert row["layer1_firing_rate"] < 1.0 and row["layer2_firing_rate"] < 1.0, row
