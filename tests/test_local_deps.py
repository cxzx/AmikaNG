"""程序目录自包含依赖挂载测试。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from amika_ng import local_deps


class LocalDepsTests(unittest.TestCase):
    def test_program_root_and_local_roots(self):
        root = local_deps.program_root()
        self.assertTrue((root / "amika_ng").is_dir())
        roots = local_deps.local_roots(root)
        self.assertIn((root / "runtime" / "pydeps").resolve(), roots)
        self.assertEqual(sys.path[0], str(roots[0]))

    def test_self_developed_modules_load_from_program_dir(self):
        res = local_deps.resolve_self_developed()
        self.assertTrue(all(v["ok"] for v in res.values()), res)
        for name in ("amika_ng.selfmodel.ndcore", "amika_ng.selfmodel.toolbox"):
            self.assertTrue(res[name]["local"], res[name])

    def test_dependency_report(self):
        rep = local_deps.dependency_report(("numpy",))
        self.assertFalse(rep["missing_required"])
        self.assertTrue(rep["self_developed_ok"])
        self.assertTrue(rep["dependencies"]["numpy"]["available"])
        self.assertTrue(rep["runtime"]["mounted"])
        self.assertTrue(local_deps.ensure_local_ready())


if __name__ == "__main__":
    unittest.main()