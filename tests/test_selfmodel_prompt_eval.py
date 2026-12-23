# -*- coding: utf-8 -*-
"""提示词可靠性评测（selfmodel.prompt_eval）单元测试。"""
from __future__ import annotations

import unittest

from amika_ng.selfmodel import prompt_eval as PE
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS


class PromptEvalTests(unittest.TestCase):
    def test_parse_choice_explicit_then_standalone(self):
        self.assertEqual(PE.parse_choice("答案是 B。", ["A", "B", "C"]), "B")
        self.assertEqual(PE.parse_choice("Answer: c", ["A", "B", "C"]), "C")
        self.assertEqual(PE.parse_choice("我觉得 A 更合理", ["A", "B"]), "A")
        self.assertIsNone(PE.parse_choice("我不知道", ["A", "B"]))
        self.assertIsNone(PE.parse_choice("", ["A", "B"]))

    def test_summarize_predictions(self):
        predictions = {
            "q1": {"P0": "A", "P1": "A", "P2": "B"},   # 2/3 正确，有敏感性
            "q2": {"P0": "C", "P1": "C", "P2": "C"},   # 全部一致错误
            "q3": {"P0": "B", "P1": "B", "P2": None},  # 2/3 恢复，全对
        }
        gold = {"q1": "A", "q2": "A", "q3": "B"}
        out = PE.summarize_predictions(predictions, gold)
        self.assertTrue(out["ok"])
        self.assertEqual(out["n_questions"], 3)
        self.assertEqual(out["n_evaluations"], 9)
        self.assertAlmostEqual(out["recovery_rate"], 8 / 9, places=3)
        self.assertAlmostEqual(out["accuracy"], 4 / 9, places=3)
        self.assertGreater(out["prompt_sensitivity"], 0.0)
        self.assertAlmostEqual(out["consistent_wrong_rate"], 1 / 3, places=3)
        self.assertIn("P0", out["variant_accuracy"])

    def test_perfect_consistency(self):
        predictions = {"q1": {"P0": "B", "P1": "B"}, "q2": {"P0": "A", "P1": "A"}}
        gold = {"q1": "B", "q2": "A"}
        out = PE.summarize_predictions(predictions, gold)
        self.assertEqual(out["accuracy"], 1.0)
        self.assertEqual(out["agreement"], 1.0)
        self.assertEqual(out["prompt_sensitivity"], 0.0)
        self.assertEqual(out["consistent_wrong_rate"], 0.0)

    def test_evaluate_responses_from_raw_records(self):
        records = [
            {"question_id": "q1", "variant": "minimal", "response": "答案: A", "gold": "A"},
            {"question_id": "q1", "variant": "role", "response": "Answer: B", "gold": "A"},
            {"question_id": "q2", "variant": "minimal", "response": "C", "gold": "C"},
            {"question_id": "q2", "variant": "role", "response": "我认为 C", "gold": "C"},
        ]
        out = PE.evaluate_responses(records, ["A", "B", "C"])
        self.assertEqual(out["n_questions"], 2)
        self.assertAlmostEqual(out["accuracy"], 0.75, places=3)
        self.assertAlmostEqual(out["recovery_rate"], 1.0, places=3)
        self.assertAlmostEqual(out["agreement"], 0.5, places=3)

    def test_capability_registered(self):
        names = {s["name"] for s in CAPABILITY_SPECS}
        self.assertIn("eval.prompt_reliability", names)


if __name__ == "__main__":
    unittest.main()