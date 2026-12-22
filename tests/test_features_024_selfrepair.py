"""0.24.0 自动修复与自编程能力测试。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng import autorepair as ar


class TestAutoRepairProgramming(unittest.TestCase):
    def test_policy_exposes_capabilities_and_forbidden_effects(self):
        p = ar.repair_policy()
        ids = {c["id"] for c in p["capabilities"]}
        self.assertTrue({"diagnose", "restore_golden", "generate_code", "propose_patch", "apply_code_patch"} <= ids)
        self.assertTrue(any("内核" in x for x in p["forbidden"]))
        self.assertTrue(any("allow_source_patch" in x or "apply+confirm" in x for x in p["forbidden"]))

    def test_target_guard_blocks_escape_and_policy_self(self):
        for bad in ("../outside.py", "/etc/passwd", "amika_ng/assets/x.py", "amika_ng/autorepair.py", "amika_ng/x.txt"):
            dst, err = ar._normalize_target(bad)
            self.assertIsNone(dst, bad)
            self.assertTrue(err, bad)

    def test_propose_validate_apply_with_backup_rollback_and_allow_code(self):
        orig_pkg = ar._pkg_root
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "amika_ng"
            pkg.mkdir()
            target = pkg / "demo.py"
            target.write_text("def answer():\n    return 1\n", encoding="utf-8")
            cfg = {"state_dir": str(Path(td) / "state")}
            ar._pkg_root = lambda: pkg
            try:
                # 语法错误补丁：可以生成提案但校验失败
                bad = ar.propose_patch("amika_ng/demo.py", "def broken(:\n", reason="bad", config=cfg)
                self.assertTrue(bad["ok"])
                self.assertFalse(bad["syntax_ok"])
                self.assertFalse(ar.validate_proposal(bad["id"], cfg)["ok"])
                # 危险调用补丁被拒绝校验
                danger = ar.propose_patch("amika_ng/demo.py", "def f():\n    return eval('1')\n", config=cfg)
                self.assertFalse(ar.validate_proposal(danger["id"], cfg)["ok"])
                # 合法补丁
                good_source = "def answer():\n    return 42\n"
                prop = ar.propose_patch("amika_ng/demo.py", good_source, reason="fix answer", config=cfg)
                self.assertTrue(prop["ok"] and prop["syntax_ok"], prop)
                self.assertTrue(ar.validate_proposal(prop["id"], cfg)["ok"])
                # 预览不写
                prev = ar.apply_proposal(prop["id"], cfg, apply=False, confirm=False, allow_source_patch=False)
                self.assertTrue(prev["ok"] and not prev["apply"])
                self.assertEqual(target.read_text(encoding="utf-8"), "def answer():\n    return 1\n")
                # 缺 allow-code 拒绝
                denied = ar.apply_proposal(prop["id"], cfg, apply=True, confirm=True, allow_source_patch=False)
                self.assertFalse(denied["ok"])
                # 显式允许后应用，并生成备份
                applied = ar.apply_proposal(prop["id"], cfg, apply=True, confirm=True, allow_source_patch=True)
                self.assertTrue(applied["ok"] and applied["apply"], applied)
                self.assertEqual(target.read_text(encoding="utf-8"), good_source)
                self.assertTrue(Path(applied["backup"]).exists())
                self.assertIn("return 1", Path(applied["backup"]).read_text(encoding="utf-8"))
            finally:
                ar._pkg_root = orig_pkg

    def test_diagnose_self_runs_readonly(self):
        d = ar.diagnose_self()
        self.assertIn("issues", d)
        self.assertGreaterEqual(d.get("syntax_checked", 0), 20)
        self.assertIn("apply_code_patch", d.get("capabilities", []))


if __name__ == "__main__":
    unittest.main()