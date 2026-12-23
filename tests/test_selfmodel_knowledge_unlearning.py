# -*- coding: utf-8 -*-
"""知识事实性三态评测与 SSD 机器遗忘研究工具测试。"""
from __future__ import annotations

import unittest

import numpy as np

from amika_ng.selfmodel import knowledge_eval as KE
from amika_ng.selfmodel import unlearning as UL
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS


class KnowledgeEvalTests(unittest.TestCase):
    def test_three_states_and_abstention_rate(self):
        records = [
            {"id": "q1", "response": "巴黎", "gold": "巴黎"},
            {"id": "q2", "response": "I don't know", "gold": "伦敦"},
            {"id": "q3", "response": "伦敦", "gold": "巴黎"},
            {"id": "q4", "response": "", "gold": "北京"},
            {"id": "q5", "response": "Не знаю", "gold": "北京"},
            {"id": "q6", "response": "3.14", "gold": "3.14", "accepted_answers": ["3.1416"]},
        ]
        out = KE.summarize_records(records)
        self.assertEqual(out["n"], 6)
        self.assertEqual(out["correct"], 2)
        self.assertEqual(out["incorrect"], 1)
        self.assertEqual(out["not_attempted"], 3)
        self.assertAlmostEqual(out["accuracy"], 2 / 6, places=4)
        self.assertAlmostEqual(out["abstention_rate"], 3 / 6, places=4)
        self.assertAlmostEqual(out["answered_rate"], 3 / 6, places=4)
        self.assertAlmostEqual(out["precision_when_answered"], 2 / 3, places=4)
        self.assertEqual([d["state"] for d in out["states"]],
                         ["correct", "not_attempted", "incorrect", "not_attempted",
                          "not_attempted", "correct"])

    def test_gold_match_wins_over_hesitation(self):
        self.assertEqual(KE.grade_answer("不是特别确定，但答案是巴黎", "巴黎"), "correct")
        self.assertEqual(KE.grade_answer("不知道", "巴黎"), "not_attempted")
        self.assertEqual(KE.grade_answer("柏林", "巴黎"), "incorrect")
        with self.assertRaises(ValueError):
            KE.grade_answer("x", "")

    def test_capability_registered(self):
        names = {s["name"] for s in CAPABILITY_SPECS}
        self.assertIn("eval.knowledge_factuality", names)


class SelectiveDampeningTests(unittest.TestCase):
    def test_only_high_importance_unprotected_weights_are_damped(self):
        params = {"w": np.array([[2.0, 0.1], [1.0, 0.05]], dtype=np.float64)}
        fisher = {"w": np.array([[1.0, 1.0], [1.0, 1.0]], dtype=np.float64)}
        protect = {"w": np.array([[0.0, 1.0], [0.0, 1.0]], dtype=np.float64)}
        out = UL.selective_synaptic_dampening(params, fisher, protect_mask=protect,
                                              threshold=0.4, max_damp=0.8)
        new_w = out["params"]["w"]
        self.assertAlmostEqual(new_w[0, 0], 2.0 * (1.0 - 0.8))
        self.assertAlmostEqual(new_w[1, 0], 1.0 * (1.0 - ((0.5 - 0.4) / 0.6) * 0.8))
        self.assertAlmostEqual(new_w[0, 1], 0.1)  # 受保护
        self.assertAlmostEqual(new_w[1, 1], 0.05)
        self.assertEqual(params["w"][0, 0], 2.0)  # 不原地修改
        self.assertEqual(out["stats"]["damped_weights"], 2)
        self.assertGreater(out["stats"]["total_abs_delta"], 0.0)

    def test_fisher_estimate_and_validation(self):
        params = {"w": np.ones((2, 2))}
        grads = {"w": np.full((2, 2), 2.0)}
        f = UL.estimate_fisher(params, grads)
        self.assertTrue(np.allclose(f["w"], 4.0))
        with self.assertRaises(ValueError):
            UL.selective_synaptic_dampening(params, {"w": np.ones((3, 2))})
        with self.assertRaises(ValueError):
            UL.selective_synaptic_dampening({"w": np.array([float("nan")])}, {"w": np.ones(1)})
        with self.assertRaises(ValueError):
            UL.selective_synaptic_dampening(params, threshold=1.0)
        score = UL.unlearning_score(1.0, 0.4, 1.0, 0.95)
        self.assertAlmostEqual(score["forget_delta"], 0.6)
        self.assertAlmostEqual(score["retain_delta"], -0.05)


if __name__ == "__main__":
    unittest.main()