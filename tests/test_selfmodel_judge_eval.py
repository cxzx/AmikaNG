# -*- coding: utf-8 -*-
"""多尝试裁判聚合测试（rubric 校验 / 确定性代码扣分 / 票数加权）。"""
from __future__ import annotations

import math
import unittest

from amika_ng.selfmodel import judge_eval as JE


class ParseJudgeScoresTests(unittest.TestCase):
    def test_accepts_dict_and_json_and_clamps(self):
        self.assertEqual(JE.parse_judge_scores({"relevance": 8, "logic": 9, "coherence": 7}),
                         {"relevance": 8.0, "logic": 9.0, "coherence": 7.0})
        json_scores = '{"scores": {"relevance": 12, "logic": 0, "coherence": 5.5}}'
        self.assertEqual(JE.parse_judge_scores(json_scores),
                         {"relevance": 10.0, "logic": 1.0, "coherence": 5.5})

    def test_rejects_missing_or_invalid_dimensions(self):
        with self.assertRaises(ValueError):
            JE.parse_judge_scores({"relevance": 8, "logic": 9})
        with self.assertRaises(ValueError):
            JE.parse_judge_scores({"relevance": "很好", "logic": 9, "coherence": 7})
        with self.assertRaises(ValueError):
            JE.parse_judge_scores({"relevance": float("nan"), "logic": 9, "coherence": 7})
        with self.assertRaises(ValueError):
            JE.parse_judge_scores("  ")
        with self.assertRaises(ValueError):
            JE.parse_judge_scores("not json")


class CodePenaltyTests(unittest.TestCase):
    def test_runtime_heavier_than_syntax_and_capped(self):
        self.assertEqual(JE.code_penalty({"syntax": 1, "runtime": 2}), 6.5)
        self.assertEqual(JE.code_penalty(["import", "import"]), 1.0)
        self.assertEqual(JE.code_penalty({"runtime": 9}), 10.0)
        self.assertEqual(JE.code_penalty(None), 0.0)
        with self.assertRaises(ValueError):
            JE.code_penalty({"runtime": -1})

    def test_score_trace_weights_and_penalty(self):
        out = JE.score_trace({"relevance": 8, "logic": 9, "coherence": 7}, {"runtime": 1})
        self.assertAlmostEqual(out["rubric"], 8.35, places=4)
        self.assertEqual(out["code_penalty"], 3.0)
        self.assertAlmostEqual(out["final"], 5.35, places=4)


class SkipJudgeTests(unittest.TestCase):
    def test_skip_only_on_enough_identical_answers(self):
        self.assertTrue(JE.should_skip_judge(["Paris", " paris.", "PARIS"])["skip"])
        self.assertFalse(JE.should_skip_judge(["Paris", "paris"])["skip"])
        self.assertFalse(JE.should_skip_judge(["Paris", "Lyon", "Paris"])["skip"])
        self.assertFalse(JE.should_skip_judge([])["skip"])


class AggregateTracesTests(unittest.TestCase):
    def test_groups_drops_low_traces_and_ranks(self):
        traces = [
            {"answer": "巴黎", "scores": {"relevance": 9, "logic": 9, "coherence": 8}},
            {"answer": "巴黎", "scores": {"relevance": 8, "logic": 8, "coherence": 8}},
            {"answer": "巴黎", "scores": {"relevance": 5, "logic": 5, "coherence": 5}},
            {"answer": "伦敦", "scores": {"relevance": 7, "logic": 7, "coherence": 7}},
        ]
        out = JE.aggregate_traces(traces, threshold=6.0)
        self.assertEqual(out["n_traces"], 4)
        self.assertEqual(out["n_answers"], 2)
        self.assertEqual(out["kept_traces"], 3)
        self.assertEqual(out["dropped_traces"], 1)
        top = out["top"]
        self.assertEqual(top["answer"], "巴黎")
        self.assertEqual(top["votes"], 2)
        self.assertAlmostEqual(top["mean"], 8.4, places=4)
        expected = 8.4 * (1 + 0.05 * math.log2(3))
        self.assertAlmostEqual(top["rank_score"], expected, places=4)

    def test_all_below_threshold_keeps_best_of_group(self):
        out = JE.aggregate_traces([
            {"answer": "A", "scores": {"relevance": 4, "logic": 4, "coherence": 4}},
            {"answer": "A", "scores": {"relevance": 3, "logic": 3, "coherence": 3}},
        ], threshold=6.0)
        self.assertEqual(out["n_answers"], 1)
        self.assertEqual(out["top"]["votes"], 1)
        self.assertAlmostEqual(out["top"]["mean"], 4.0, places=4)
        self.assertEqual(out["dropped_traces"], 1)

    def test_unjudged_traces_are_not_scored_or_guessed(self):
        out = JE.aggregate_traces([
            {"answer": "A", "scores": None},
            {"answer": "B", "scores": {"relevance": 1, "logic": 1}},
        ])
        self.assertEqual(out["unjudged_traces"], 2)
        self.assertEqual(out["n_answers"], 0)
        self.assertIsNone(out["top"])

    def test_normalized_answers_share_a_group(self):
        out = JE.aggregate_traces([
            {"answer": "Paris.", "scores": {"relevance": 8, "logic": 8, "coherence": 8}},
            {"answer": "paris", "scores": {"relevance": 8, "logic": 8, "coherence": 8}},
        ])
        self.assertEqual(out["n_answers"], 1)
        self.assertEqual(out["top"]["votes"], 2)


if __name__ == "__main__":
    unittest.main()