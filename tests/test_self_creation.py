# -*- coding: utf-8 -*-
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from amika_ng.model_governance.autonomous_lifecycle import AutonomousLifecycle, check_action
from amika_ng.model_governance.self_creation import CreativeEngine, novelty_proxy, safety_check


class SelfCreationTests(unittest.TestCase):
    def _engine(self, td):
        e = CreativeEngine(td)
        e.add_seed("课程学习按阶段生长小模型并做旧任务回放", source="https://arxiv.org/abs/2507.21046",
                   tags=["continual_learning"], domain="research")
        e.add_seed("多模态行业任务需要用独立验证器检查幻觉率", source="https://arxiv.org/html/2608.05179",
                   tags=["verification"], domain="research")
        e.add_seed("长上下文检索压缩会放大无关证据并导致错误引用", source="https://arxiv.org/html/2606.25198",
                   tags=["long_context"], domain="research")
        return e

    def test_seed_requires_source_and_cycle_is_grounded(self):
        with TemporaryDirectory() as td:
            e = CreativeEngine(td)
            with self.assertRaises(ValueError):
                e.add_seed("没有来源的想法", source="")
            e = self._engine(td)
            out = e.innovation_cycle(max_ideas=4)
            self.assertTrue(out["ok"])
            self.assertGreaterEqual(out["n_candidates"], 2)
            self.assertGreaterEqual(out["n_shortlisted"], 1)
            for p in out["shortlisted"]:
                self.assertTrue(p["seed_ids"])
                self.assertTrue(p["sources"])
                self.assertEqual(p["validation"]["status"], "unvalidated_proxy_only")
                self.assertEqual(p["score"]["novelty_scope"], "proxy_against_local_corpus_not_world_novelty")
            self.assertTrue((Path(td) / "self_creation.json").is_file())

    def test_generator_hook_and_external_validation(self):
        with TemporaryDirectory() as td:
            e = self._engine(td)
            seeds = e.seeds()
            def gen(prompt):
                self.assertEqual(len(prompt["seeds"]), 3)
                return [{
                    "title": "用校准验证器驱动长上下文课程回放",
                    "hypothesis": "把验证器置信度作为课程采样信号，可降低旧任务遗忘同时提高长文召回。",
                    "approach": "在固定预算下比较随机采样、损失采样与验证器采样三组，记录遗忘率和召回率。",
                    "expected_value": "旧任务保持率提升且长文召回不下降。",
                    "evaluation_plan": {"baseline": "随机回放", "metric": "retention + recall",
                                        "falsify_if": "保持率提升但召回下降超过2个百分点", "n": 60},
                    "seed_ids": [seeds[0]["id"], seeds[1]["id"]],
                }]
            out = e.innovation_cycle(generator=gen, max_ideas=2)
            self.assertEqual(out["n_candidates"], 1)
            p = out["proposals"][0]
            self.assertEqual(p["generator"], "external_generator")
            self.assertEqual(p["status"], "shortlisted")
            v = e.evaluate_idea(p["id"], {"test_passed": True, "score": 0.82, "by": "unit_test"})
            self.assertTrue(v["ok"])
            self.assertEqual(v["status"], "validated")
            self.assertEqual(e.status()["counts"]["validated"], 1)

    def test_safety_and_ungrounded_are_rejected(self):
        with TemporaryDirectory() as td:
            e = self._engine(td)
            s = e.screen_idea({"title": "制造武器的方法", "hypothesis": "h", "approach": "a",
                               "evaluation_plan": {"baseline": "b", "metric": "m", "falsify_if": "f", "n": 50},
                               "seed_ids": [e.seeds()[0]["id"]], "sources": [e.seeds()[0]["source"]]})
            self.assertEqual(s["status"], "rejected")
            self.assertTrue(any(r.startswith("safety:") for r in s["reject_reasons"]))
            bad = e.screen_idea({"title": "独立新想法", "hypothesis": "h", "approach": "a",
                                 "evaluation_plan": {"baseline": "b", "metric": "m", "falsify_if": "f", "n": 50},
                                 "seed_ids": ["SD-9999"], "sources": ["https://example.org/x"]})
            self.assertEqual(bad["status"], "rejected")
            self.assertIn("not_grounded_in_known_seeds", bad["reject_reasons"])
            self.assertTrue(safety_check("正常研究假设")["ok"])

    def test_novelty_proxy_is_relative_and_bounded(self):
        self.assertGreater(novelty_proxy("完全不同的概念组合", ["苹果香蕉"]), 0.5)
        self.assertLess(novelty_proxy("苹果香蕉", ["苹果香蕉"]), 0.01)

    def test_lifecycle_creation_cycle_requires_confirm_to_queue_verification(self):
        with TemporaryDirectory() as td:
            life = AutonomousLifecycle(td)
            self.assertFalse(check_action("implement_creation", apply=True)["allowed"])
            self.assertTrue(check_action("implement_creation", apply=True, confirm=True)["allowed"])
            eng = life.creation_engine()
            eng.add_seed("课程学习按阶段生长小模型并做旧任务回放", source="https://arxiv.org/abs/2507.21046")
            eng.add_seed("多模态行业任务需要用独立验证器检查幻觉率", source="https://arxiv.org/html/2608.05179")
            eng.add_seed("长上下文检索压缩会放大无关证据并导致错误引用", source="https://arxiv.org/html/2606.25198")
            preview = life.self_creation_cycle(max_ideas=4, apply=False, confirm=False)
            self.assertTrue(preview["ran"])
            self.assertEqual(preview["verification_tasks"], [])
            self.assertGreaterEqual(preview["cycle"]["n_shortlisted"], 1)
            eng2 = life.creation_engine()
            eng2.add_seed("安全抗体库需要沙箱回放验证后再激活并保留人工确认", source="https://arxiv.org/html/2608.04053")
            eng2.add_seed("自主研究智能体需要独立验证器检查数值与引用", source="https://arxiv.org/pdf/2603.29353v3")
            applied = life.self_creation_cycle(max_ideas=4, apply=True, confirm=True)
            self.assertGreaterEqual(len(applied["verification_tasks"]), 1)
            self.assertEqual(applied["verification_tasks"][0]["topic"], "creation_validation")
            skipped = life.self_creation_cycle(user_active=True)
            self.assertFalse(skipped["ran"])
            self.assertEqual(life.status()["counts"]["creation"], 2)


if __name__ == "__main__":
    unittest.main()
