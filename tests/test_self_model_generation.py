# -*- coding: utf-8 -*-
import unittest
from tempfile import TemporaryDirectory

from amika_ng.model_governance.autonomous_lifecycle import AutonomousLifecycle
from amika_ng.model_governance.self_creation import CreativeEngine
from amika_ng.model_governance.self_model_generator import SelfModelIdeaGenerator, candidate_from_text


class FakeBackend:
    def __init__(self, text="", available=True):
        self.text = text
        self.available = available
        self.calls = []

    def status(self):
        return {"available": self.available, "model_id": "fake-self", "params": 1234,
                "last_error": "" if self.available else "not trained"}

    def answer(self, prompt, **kw):
        self.calls.append((prompt, kw))
        return {"text": self.text, "model": "fake-self", "tokens": 42, "latency_ms": 1.5,
                "mean_logprob": -0.5}


class SelfModelGenerationTests(unittest.TestCase):
    def _prompt(self):
        return {"task": "propose_grounded_ideas", "domain": "research", "max_ideas": 2,
                "seeds": [{"id": "SD-0001", "text": "课程学习阶段生长", "source": "https://arxiv.org/abs/2507.21046"},
                          {"id": "SD-0002", "text": "独立验证器检查幻觉", "source": "https://arxiv.org/html/2608.05179"}]}

    def test_structured_json_output_is_accepted_and_shortlisted(self):
        text = '''```json
{"title":"验证器驱动课程回放","hypothesis":"用独立验证器分数做课程采样，降低遗忘并维持长文召回。","approach":"对照随机回放与损失回放，记录保持率和召回率。","evaluation_plan":{"baseline":"随机回放","metric":"retention+recall","falsify_if":"召回下降超过2个百分点","n":60},"seed_ids":["SD-0001","SD-0002"]}
```'''
        gen = SelfModelIdeaGenerator(backend=FakeBackend(text), max_new_tokens=64)
        cands = gen(prompt=self._prompt())
        self.assertEqual(len(cands), 1)
        self.assertTrue(cands[0]["structured"])
        self.assertEqual(cands[0]["generator"], "amika_self_model")
        self.assertEqual(gen.status()["last"]["ok"], True)
        self.assertEqual(gen.status()["last"]["tokens"], 42)

        with TemporaryDirectory() as td:
            e = CreativeEngine(td)
            e.add_seed("课程学习阶段生长", source="https://arxiv.org/abs/2507.21046")
            e.add_seed("独立验证器检查幻觉", source="https://arxiv.org/html/2608.05179")
            out = e.innovation_cycle(generator=lambda p: cands, max_ideas=2)
            self.assertEqual(out["proposals"][0]["status"], "shortlisted")

    def test_unstructured_output_is_kept_but_rejected_by_screen(self):
        gen = SelfModelIdeaGenerator(backend=FakeBackend("我觉得可以继续训练模型就会变好"))
        cands = gen(prompt=self._prompt())
        self.assertEqual(len(cands), 1)
        self.assertFalse(cands[0]["structured"])
        with TemporaryDirectory() as td:
            e = CreativeEngine(td)
            e.add_seed("课程学习阶段生长", source="https://arxiv.org/abs/2507.21046")
            out = e.innovation_cycle(generator=lambda p: cands, max_ideas=1)
            self.assertEqual(out["n_candidates"], 1)
            self.assertEqual(out["n_shortlisted"], 0)
            self.assertIn("evaluation_plan_incomplete", out["proposals"][0]["reject_reasons"])

    def test_unavailable_backend_returns_empty_and_lifecycle_falls_back_to_template(self):
        gen = SelfModelIdeaGenerator(backend=FakeBackend("", available=False))
        self.assertEqual(gen(prompt=self._prompt()), [])
        self.assertFalse(gen.status()["last"]["ok"])

        with TemporaryDirectory() as td:
            life = AutonomousLifecycle(td)
            eng = life.creation_engine()
            eng.add_seed("课程学习阶段生长", source="https://arxiv.org/abs/2507.21046")
            eng.add_seed("独立验证器检查幻觉", source="https://arxiv.org/html/2608.05179")
            eng.add_seed("长上下文压缩会产生错误引用", source="https://arxiv.org/html/2606.25198")
            out = life.self_creation_cycle(max_ideas=3, use_self_model=True,
                                           generator=lambda p: [])
            self.assertTrue(out["ran"])
            self.assertTrue(out["cycle"].get("fallback"))
            self.assertGreaterEqual(out["cycle"]["n_shortlisted"], 1)
            self.assertEqual(out["record"]["use_self_model"], True)

    def test_candidate_parser_rejects_empty(self):
        self.assertIsNone(candidate_from_text("", self._prompt(), structured=False))


if __name__ == "__main__":
    unittest.main()
