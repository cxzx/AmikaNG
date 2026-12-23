"""安装器现代化（--dry-run / --uninstall）与引导脚本存在性回归测试。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InstallerModernTests(unittest.TestCase):
    def test_installer_dry_run_all_languages(self):
        for lang in ("zh-CN", "en-US", "ru-RU"):
            with tempfile.TemporaryDirectory() as tmp:
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "installer" / "amika_installer.py"),
                     "--dry-run", "--lang", lang, "--dir", tmp, "--silent"],
                    capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                self.assertIn(tmp, proc.stdout)
                self.assertFalse((Path(tmp) / "amika_ng").exists())

    def test_installer_help_mentions_new_flags(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "installer" / "amika_installer.py"), "--help", "--lang", "en-US"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--dry-run", proc.stdout)
        self.assertIn("--uninstall", proc.stdout)

    def test_installer_uninstall_removes_launchers(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "AmikaNG.cmd").write_text("@echo off\n", encoding="utf-8")
            (d / "AmikaNG-SetupEnv.cmd").write_text("@echo off\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(ROOT / "installer" / "amika_installer.py"),
                 "--uninstall", "--lang", "en-US", "--dir", str(d), "--silent"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertFalse((d / "AmikaNG.cmd").exists())
            self.assertFalse((d / "AmikaNG-SetupEnv.cmd").exists())

    def test_bootstrap_scripts_and_manifests_exist(self):
        for rel in ("installer/install.ps1", "installer/install.sh", "installer/AmikaNG.Setup.iss",
                    "installer/build_inno.ps1", "installer/README.md",
                    "docs/deploy_guide.md", "docs/site/index.html", "llms.txt", "CITATION.cff",
                    "amika_ng/assets/branding/AmikaNG.ico", "docs/site/assets/logo.png"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        ps1 = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("DryRun", ps1)
        self.assertIn("Uninstall", ps1)
        sh = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
        self.assertIn("--dry-run", sh)
        self.assertIn("--uninstall", sh)
        iss = (ROOT / "installer" / "AmikaNG.Setup.iss").read_text(encoding="utf-8")
        self.assertIn("AppVersion", iss)
        self.assertIn("UninstallRun", iss)


if __name__ == "__main__":
    unittest.main()