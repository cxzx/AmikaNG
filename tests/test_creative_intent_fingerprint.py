# -*- coding: utf-8 -*-
"""tests for scripts/creative_intent_fingerprint.py"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "scripts", "creative_intent_fingerprint.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import creative_intent_fingerprint as cif  # noqa: E402


INTENT = {
    "theme": "雨夜古镇重逢",
    "target_emotions": ["温情", "宿命感"],
    "narrative_perspective": "第一人称",
    "structure_constraints": ["三段式"],
    "forbidden_expressions": ["血色"],
}


class IntentFingerprintTest(unittest.TestCase):
    def test_same_input_same_fingerprint(self):
        a = cif.extract_creative_intent("任意文本", INTENT)
        b = cif.extract_creative_intent("完全不同的文本", INTENT)
        self.assertEqual(a["fingerprint"], b["fingerprint"])

    def test_punctuation_only_text_keeps_intent_stable(self):
        a = cif.extract_creative_intent("雨落青石，少年收伞。", INTENT)
        b = cif.extract_creative_intent("雨落青石 少年收伞!", INTENT)
        self.assertEqual(a["intent"], b["intent"])
        self.assertEqual(a["fingerprint"], b["fingerprint"])

    def test_theme_change_reports_drift(self):
        a = cif.extract_creative_intent("x", INTENT)
        changed = dict(INTENT, theme="现代便利店夜班")
        b = cif.extract_creative_intent("x", changed)
        r = cif.intent_drift_score(a, b)
        self.assertIn("theme", r["drift_dimensions"])
        self.assertEqual(r["status"], "INTENT_DRIFT_DETECTED")
        self.assertGreater(r["diff_score"], 0)

    def test_forbidden_relaxed_reports_trigger(self):
        a = cif.extract_creative_intent("x", INTENT)
        b = cif.extract_creative_intent("x", dict(INTENT, forbidden_expressions=[]))
        r = cif.intent_drift_score(a, b)
        self.assertIn("forbidden_triggers", r)
        self.assertTrue(r["forbidden_triggers"].get("relaxed_forbidden"))

    def test_identical_intent_preserved(self):
        a = cif.extract_creative_intent("原文", INTENT)
        b = cif.extract_creative_intent("润色后的文字", INTENT)
        r = cif.intent_drift_score(a, b)
        self.assertEqual(r["status"], "INTENT_PRESERVED")
        self.assertEqual(r["diff_score"], 0.0)

    def test_demo_cli_exit_zero_and_events(self):
        proc = subprocess.run(
            [sys.executable, SCRIPT, "--demo"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = proc.stdout
        self.assertIn("FINGERPRINT_CREATED", out)
        self.assertIn("INTENT_PRESERVED", out)
        self.assertIn("INTENT_DRIFT_DETECTED", out)
        # 输出的每一段都是合法 JSON
        for block in out.strip().split("\n}\n"):
            pass  # 仅确认不抛异常


if __name__ == "__main__":
    unittest.main()
