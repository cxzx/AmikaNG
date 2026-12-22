"""运行时依赖包统一收编到程序目录与统一加载回归（0.39.3）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RuntimeDepsBundleTests(unittest.TestCase):
    def test_manifest_is_single_source_with_all_packages(self):
        manifest = json.loads((ROOT / "amika_ng" / "runtime_manifest.json").read_text(encoding="utf-8"))
        names = {p["name"] for p in manifest["packages"]}
        for required in ("numpy", "onnxruntime-directml", "sounddevice", "soundcard",
                         "python-docx", "pypdf", "opencv-python-headless", "reportlab",
                         "python-pptx", "openpyxl", "pillow", "psutil", "typing-extensions"):
            self.assertIn(required, names)
        self.assertEqual(manifest.get("policy"), "program_dir_first_no_mixed_reload")

    def test_status_reports_every_manifest_package_from_program_dir(self):
        from amika_ng import runtime_deps
        info = runtime_deps.status()
        bad = {k: v for k, v in (info.get("required") or {}).items()
               if not (v.get("available") and v.get("from_program_dir"))}
        self.assertTrue(info.get("ok"), {"mounted": info.get("mounted"), "missing": info.get("missing"), "bad": bad})
        self.assertEqual(info.get("policy"), "program_dir_first_no_mixed_reload")
        self.assertGreaterEqual(info.get("bundled_count", 0), len(runtime_deps.manifest_packages()))
        req = info.get("required") or {}
        for pkg in ("numpy", "onnxruntime-directml", "reportlab", "python-pptx", "openpyxl",
                    "pillow", "psutil", "python-docx", "pypdf", "opencv-python-headless"):
            self.assertIn(pkg, req)
            self.assertTrue(req[pkg]["available"], req[pkg])
            self.assertTrue(req[pkg]["from_program_dir"], req[pkg])
            self.assertIn("runtime", req[pkg]["origin"].lower())
            self.assertIn("pydeps", req[pkg]["origin"].lower())

    def test_no_system_site_packages_needed(self):
        code = (
            "import json, pathlib, sys\n"
            "root = pathlib.Path(r'" + str(ROOT) + "')\n"
            "sys.path.insert(0, str(root))\n"
            "import amika_ng\n"
            "from amika_ng import runtime_deps\n"
            "out = {}\n"
            "for item in runtime_deps.manifest_packages():\n"
            "    mod = __import__(item['module'])\n"
            "    origin = getattr(mod, '__file__', None) or (list(getattr(mod, '__path__', []) or ['']) or [''])[0]\n"
            "    out[item['name']] = str(pathlib.Path(origin).resolve())\n"
            "print('__JSON__' + json.dumps(out))\n"
        )
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        out = subprocess.check_output([sys.executable, "-I", "-S", "-c", code], cwd=str(ROOT),
                                      env=env, text=True, timeout=180)
        line = next(x for x in out.splitlines() if x.startswith("__JSON__"))
        result = json.loads(line[len("__JSON__"):])
        pydeps = str((ROOT / "runtime" / "pydeps").resolve()).lower()
        for pkg, origin in result.items():
            self.assertTrue(origin.lower().startswith(pydeps), f"{pkg}: {origin}")

    def test_com_init_before_soundcard_import_is_safe(self):
        """先初始化 COM（采集前）再导入 soundcard 不得失败；soundcard 也必须来自程序目录。"""
        code = (
            "import pathlib, sys\n"
            "root = pathlib.Path(r'" + str(ROOT) + "')\n"
            "sys.path.insert(0, str(root))\n"
            "import amika_ng\n"
            "from amika_ng.selfmodel.ears import ensure_com_initialized\n"
            "ensure_com_initialized()\n"
            "import soundcard\n"
            "print('__OK__' + str(pathlib.Path(soundcard.__file__).resolve()))\n"
        )
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        out = subprocess.check_output([sys.executable, "-I", "-S", "-c", code], cwd=str(ROOT),
                                      env=env, text=True, timeout=180)
        line = next(x for x in out.splitlines() if x.startswith("__OK__"))
        origin = line[len("__OK__"):].lower()
        pydeps = str((ROOT / "runtime" / "pydeps").resolve()).lower()
        self.assertTrue(origin.startswith(pydeps), origin)

    def test_installer_build_ensures_program_dir_deps_and_unified_launch(self):
        build = (ROOT / "installer" / "build_installer.ps1").read_text(encoding="utf-8")
        self.assertIn("ensure_runtime_deps.py", build)
        self.assertIn("--target", build)
        self.assertIn("runtime\\pydeps", build)
        self.assertIn("runtime\\native", build)
        installer = (ROOT / "installer" / "amika_installer.py").read_text(encoding="utf-8")
        self.assertIn("AMIKA_PYDEPS_DIR", installer)
        self.assertIn("AMIKA_PROGRAM_DEPS", installer)
        self.assertIn("PYTHONNOUSERSITE=1", installer)
        ensure = (ROOT / "scripts" / "ensure_runtime_deps.py").read_text(encoding="utf-8")
        self.assertIn("--target", ensure)
        self.assertIn("拒绝安装", ensure)
        self.assertNotIn("pip install --user", ensure)


if __name__ == "__main__":
    unittest.main()