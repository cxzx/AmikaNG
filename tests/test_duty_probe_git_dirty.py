import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "duty_probe_git_dirty.py"
SPEC = importlib.util.spec_from_file_location("duty_probe_git_dirty", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

class DutyProbeGitDirtyTests(unittest.TestCase):
    def test_classify_bucket(self):
        self.assertEqual(MODULE.classify_bucket("scripts/probe.py"), "pipeline")
        self.assertEqual(MODULE.classify_bucket("docs/DUTY.md"), "docs")
        self.assertEqual(MODULE.classify_bucket("team/roles.json"), "other")

    def test_parse_porcelain(self):
        entries = MODULE.parse_porcelain(" M scripts/probe.py\n?? docs/new.md\n")
        self.assertEqual(entries[0]["status"], "M")
        self.assertEqual(entries[0]["path"], "scripts/probe.py")
        self.assertEqual(entries[1]["status"], "??")
        self.assertEqual(entries[1]["path"], "docs/new.md")

    def test_missing_repo_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            report = MODULE.probe_repo(Path(temp_dir) / "missing")
        self.assertFalse(report["exists"])
        self.assertEqual(report["error"], "directory_not_found")

if __name__ == "__main__":
    unittest.main()
