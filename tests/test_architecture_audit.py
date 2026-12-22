"""架构边界审计回归。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_audit():
    path = ROOT / "scripts" / "audit_architecture.py"
    spec = importlib.util.spec_from_file_location("amika_arch_audit", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ArchitectureAuditTests(unittest.TestCase):
    def test_audit_passes_and_numpy_primary(self):
        result = _load_audit().audit()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["coverage"]["coverage"], 1.0)
        self.assertEqual(result["external_ml_violations"], [])
        self.assertEqual(result["layer_violations"], [])
        self.assertEqual(result["legacy_modules_present"], [])
        self.assertEqual(result["primary_policy"], "numpy_ndarray_primary")
        self.assertGreaterEqual(result["direct_numpy_core"], 35)

    def test_audit_cli_json(self):
        out = subprocess.check_output(
            [sys.executable, str(ROOT / "scripts" / "audit_architecture.py"), "--json"],
            cwd=str(ROOT), text=True,
        )
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["coverage"]["unclassified"], [])


if __name__ == "__main__":
    unittest.main()