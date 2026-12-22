"""程序目录依赖加载器回归。"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ProgramDepsTests(unittest.TestCase):
    def test_runtime_deps_status(self):
        from amika_ng import runtime_deps
        info = runtime_deps.status()
        self.assertIn("mounted", info)
        self.assertEqual(info.get("policy"), "program_dir_first_no_mixed_reload")
        self.assertIn("numpy", info.get("required") or {})
        self.assertTrue(info["required"]["numpy"]["available"])

    def test_fresh_process_loads_numpy_from_program_dir(self):
        code = (
            "import sys; sys.path.insert(0, r'" + str(ROOT) + "');"
            "import amika_ng; import numpy;"
            "print(numpy.__file__)"
        )
        out = subprocess.check_output([sys.executable, "-c", code], cwd=str(ROOT), text=True).strip()
        self.assertIn("runtime", out.lower())
        self.assertIn("pydeps", out.lower())

    def test_preimported_numpy_is_preserved(self):
        code = (
            "import sys; sys.path.insert(0, r'" + str(ROOT) + "');"
            "import numpy; before = numpy.__file__;"
            "import amika_ng; from amika_ng import runtime_deps;"
            "after = numpy.__file__;"
            "print(before); print(after);"
            "print(any(x.get('package') == 'numpy' for x in runtime_deps.status().get('system_overrides', [])))"
        )
        lines = subprocess.check_output([sys.executable, "-c", code], cwd=str(ROOT), text=True).splitlines()
        self.assertEqual(lines[0], lines[1])
        self.assertEqual(lines[2].strip(), "True")

    def test_cli_deps_json(self):
        out = subprocess.check_output(
            [sys.executable, "-m", "amika_ng", "deps", "--json"],
            cwd=str(ROOT), text=True,
        )
        data = json.loads(out)
        self.assertEqual(data["policy"], "program_dir_first_no_mixed_reload")
        self.assertIn("using_program_packages", data)


if __name__ == "__main__":
    unittest.main()