"""来源与许可隔离回归：不得再包含 OpenAmika 代码、集成入口或角色资产。"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERN = re.compile(r"openamika|mekahime", re.I)


class LicenseCleanTests(unittest.TestCase):
    def test_external_role_integration_removed(self):
        self.assertFalse((ROOT / "amika_ng" / "integrations").exists())
        self.assertFalse((ROOT / "integrations").exists())
        self.assertFalse((ROOT / "start_with_openamika.bat").exists())

    def test_product_code_has_no_external_role_references(self):
        offenders = []
        for base in ("amika_ng", "scripts", "installer", "native"):
            for path in (ROOT / base).rglob("*"):
                if not path.is_file() or path.suffix.lower() not in {".py", ".ps1", ".json", ".toml"}:
                    continue
                if "__pycache__" in path.parts or "target" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if PATTERN.search(text):
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_config_and_cli_and_agent_no_external_entry(self):
        cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertNotIn("openamika", cfg)
        self.assertNotIn("openamika_url", cfg.get("vision") or {})
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from amika_ng import cli
        parser = cli.build_parser()
        sub = next(a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict))
        self.assertNotIn("openamika", sub.choices)
        from amika_ng.agent import build_registry
        reg = build_registry({"agent": {"allow_shell": False}})
        self.assertNotIn("openamika_status", reg.names())
        self.assertNotIn("openamika", (ROOT / "amika_ng" / "config.py").read_text(encoding="utf-8").lower())

    def test_no_live2d_model_assets_shipped(self):
        bad = []
        for path in ROOT.rglob("*"):
            if any(part in {"build", "runtime", ".git", "data", "models", "logs", "output", "rescue"} for part in path.parts):
                continue
            if path.is_file() and path.suffix.lower() in {".moc3", ".model3.json", ".motion3.json", ".physics3.json"}:
                bad.append(str(path.relative_to(ROOT)))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()