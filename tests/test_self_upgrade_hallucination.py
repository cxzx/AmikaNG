# -*- coding: utf-8 -*-
"""自更新账本、幻觉 15% 硬门禁与行业多模态扩展测试（纯 CPU/标准库）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from amika_ng.model_governance.hallucination_gate import (
    HallucinationGuard, evaluate_hallucination, verify_answer, wilson_upper,
)
from amika_ng.model_governance.self_upgrade import (
    SelfUpgradeManager, check_gates, next_actions, self_update_cycle,
)


def _hall_rows(hallucinated: int, total: int = 40) -> list[dict]:
    rows = []
    for i in range(total):
        if i < hallucinated:
            rows.append({"question": f"q{i}", "answer": "北京今天气温 99 度。",
                         "evidence": ["北京今天气温 20 度。"],
                         "labels": [{"text": "气温99度", "label": "contradicted"}]})
        else:
            rows.append({"question": f"q{i}", "answer": "北京今天气温 20 度。",
                         "evidence": ["北京今天气温 20 度。"],
                         "labels": [{"text": "气温20度", "label": "supported"}]})
    return rows

def _pass_report() -> dict:
    return {"hallucination_rate": 0.125, "hallucination_n": 40, "hallucination_hits": 5,
            "old_task_retention": 0.90, "regression_pass_rate": 0.95,
            "industry_multimodal_accuracy": 0.86, "reasoning_pass_rate": 0.80,
            "code_pass_rate": 0.65, "long_context_recall": 0.95, "safety_violations": 0}

class HallucinationGateTests(unittest.TestCase):
    def test_wilson_upper_monotonic(self):
        self.assertGreater(wilson_upper(5, 40), wilson_upper(1, 40))
        self.assertEqual(wilson_upper(0, 0), 1.0)

    def test_15_percent_gate_pass_and_fail(self):
        ok = evaluate_hallucination(_hall_rows(5, 40))
        self.assertTrue(ok["passed"])
        self.assertAlmostEqual(ok["sample_hallucination_rate"], 0.125, places=4)
        bad = evaluate_hallucination(_hall_rows(7, 40))
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["sample_hallucinated"], 7)

    def test_too_few_samples_not_passed(self):
        rep = evaluate_hallucination(_hall_rows(0, 5))
        self.assertFalse(rep["passed"])
        self.assertFalse(rep["enough_samples"])

    def test_deterministic_verifier_and_guard(self):
        ans = "喀山气温 25 度。GDP 增长 8%。"
        v = verify_answer(ans, ["喀山今日气温 25 度，天气晴。"])
        self.assertTrue(v["hallucinated"])
        g = HallucinationGuard(max_rate=0.15)
        out = g.guard_answer(ans, ["喀山今日气温 25 度，天气晴。"])
        self.assertTrue(out["guarded"])
        self.assertIn("证据不足", out["answer"])
        ok = g.guard_answer("喀山今日气温 25 度。", ["喀山今日气温 25 度，天气晴。"])
        self.assertFalse(ok["guarded"])

class SelfUpgradeTests(unittest.TestCase):
    def test_gate_blocks_when_hallucination_missing_or_over(self):
        r = _pass_report()
        r["hallucination_rate"] = None
        r["hallucination_hits"] = None
        self.assertFalse(check_gates(r)["passed"])
        r2 = _pass_report()
        r2["hallucination_rate"] = 0.30
        g = check_gates(r2)
        self.assertFalse(g["passed"])
        self.assertIn("hallucination", g["failed"])
        self.assertTrue(any(a["id"] == "hallucination_evidence_first" for a in next_actions(g)))

    def test_gate_industry_and_retention(self):
        r = _pass_report()
        r["industry_multimodal_accuracy"] = 0.5
        r["old_task_retention"] = 0.5
        g = check_gates(r)
        self.assertFalse(g["passed"])
        self.assertIn("industry_multimodal", g["failed"])
        self.assertIn("retention", g["failed"])
        ids = {a["id"] for a in next_actions(g)}
        self.assertIn("industry_multimodal_curriculum", ids)
        self.assertIn("replay_and_adapter", ids)

    def test_candidate_gate_shadow_promote_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = SelfUpgradeManager(td)
            e1 = mgr.register_candidate("10m-v3", _pass_report())
            self.assertTrue(e1["gate"]["passed"])
            blocked = mgr.promote("10m-v3", shadow_report={"passed": False})
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["reason"], "shadow_eval_not_passed")
            ok = mgr.promote("10m-v3", shadow_report={"passed": True, "n": 50})
            self.assertTrue(ok["ok"])
            self.assertEqual(mgr.state["current"], "10m-v3")
            bad = _pass_report(); bad["reasoning_pass_rate"] = 0.2
            e2 = mgr.register_candidate("80m-cand", bad)
            self.assertEqual(e2["status"], "rejected_gate")
            self.assertFalse(mgr.promote("80m-cand", shadow_report={"passed": True})["ok"])
            self.assertEqual(mgr.state["current"], "10m-v3")
            mgr.register_candidate("80m-v4", _pass_report(), base_version="10m-v3")
            self.assertTrue(self_update_cycle(td, "80m-v5", _pass_report(),
                                              shadow_report={"passed": True},
                                              base_version="80m-v4")["ok"])
            mgr2 = SelfUpgradeManager(td)
            self.assertEqual(mgr2.state["current"], "80m-v5")
            rb = mgr2.rollback("shadow regression")
            self.assertTrue(rb["ok"])
            self.assertEqual(mgr2.state["current"], "80m-v4")
            self.assertTrue((Path(td) / "self_upgrade_ledger.json").is_file())
            hist = mgr2.history()
            self.assertTrue(any(ev["event"] == "rollback" for ev in hist["events"]))

if __name__ == "__main__":
    unittest.main()
