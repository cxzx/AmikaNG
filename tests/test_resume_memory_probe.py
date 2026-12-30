from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

torch = pytest.importorskip("torch")

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "experiments" / "resume_memory_probe.py"


def test_interrupt_resume_loss_continuity(tmp_path: Path) -> None:
    cmd = [sys.executable, str(SCRIPT), "--workdir", str(tmp_path),
           "--steps", "8", "--interrupt-at", "4"]
    r1 = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    assert r1.returncode == 0, r1.stderr
    r2 = subprocess.run(cmd + ["--resume"], capture_output=True, text=True, timeout=120)
    assert r2.returncode == 0, r2.stderr
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["loss_continuous"] is True
    assert report["resume_max_abs_loss_diff"] <= 1e-5
    assert len(report["losses"]) == 8
    assert report["passed"] is True
    if report["device"] == "cpu":
        assert report["gpu_peak_mb"] is None
        assert report["budget_status"] == "not_applicable_no_cuda"
    else:
        assert report["gpu_peak_mb"] is not None
        assert report["budget_status"] == "pass"


def test_budget_evaluation() -> None:
    sys.path.insert(0, str(ROOT / "experiments"))
    try:
        import resume_memory_probe as mod
    finally:
        sys.path.remove(str(ROOT / "experiments"))
    assert mod.evaluate_budget(None, 512.0) == "not_applicable_no_cuda"
    assert mod.evaluate_budget(100.0, 512.0) == "pass"
    assert mod.evaluate_budget(1024.0, 512.0) == "fail"
