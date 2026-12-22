"""拟人化人格与情绪主核回归。"""
from __future__ import annotations

import unittest

import numpy as np

from amika_ng.selfmodel.persona import (
    EMOTIONS, PersonaEngine, batch_emotion_probs, blend_traits, describe, get_persona,
    list_personas, score_text, traits,
)


class _Resp:
    def __init__(self, content):
        self.content = content
        self.model = "fake-super"
        self.raw = {"source": "amika_super"}


class _FakeBrain:
    def __init__(self):
        self.messages = []

    def chat(self, messages, **kw):
        self.messages.append([dict(m) for m in messages])
        return _Resp("我在呢，先深呼吸一下，慢慢说。")


class PersonaCoreTests(unittest.TestCase):
    def test_personas_and_numpy_traits(self):
        self.assertGreaterEqual(len(list_personas()), 3)
        t = traits("amika")
        self.assertIsInstance(t, np.ndarray)
        self.assertEqual(t.shape, (5,))
        self.assertEqual(get_persona("unknown")["id"], "amika")
        self.assertEqual(describe()["primary_backend"], "numpy_primary")
        mixed = blend_traits("amika", "genki", 0.5)
        self.assertIsInstance(mixed, np.ndarray)
        self.assertEqual(mixed.shape, (5,))
        mat = batch_emotion_probs(["好开心", "好难过", "今天天气不错"])
        self.assertIsInstance(mat, np.ndarray)
        self.assertEqual(mat.shape, (3, len(EMOTIONS)))
        self.assertAlmostEqual(float(mat.sum(axis=1)[0]), 1.0, places=4)
        self.assertIsInstance(PersonaEngine("amika").emotion.vector(), np.ndarray)

    def test_emotion_inference_and_state_ndarray(self):
        r = score_text("今天考试好累好焦虑，想哭")
        self.assertEqual(r["emotion"], "sad")
        self.assertGreater(r["intensity"], 0.5)
        eng = PersonaEngine("amika")
        st = eng.observe_turn("今天考试好累好焦虑，想哭", "我在呢")
        self.assertEqual(st["emotion"], "sad")
        self.assertIsInstance(eng.emotion.probs, np.ndarray)
        self.assertEqual(eng.emotion.probs.shape, (len(EMOTIONS),))
        self.assertLess(st["mood"]["valence"], 0.3)
        self.assertGreater(st["relationship"]["warmth"], 0.5)

    def test_happy_and_persona_switch(self):
        eng = PersonaEngine("amika")
        st = eng.observe_turn("太棒了，我今天成功了，好开心！", "真替你高兴")
        self.assertEqual(st["emotion"], "happy")
        self.assertGreater(st["mood"]["valence"], 0.2)
        prompt = eng.system_prompt()
        self.assertIn("艾米卡", prompt)
        self.assertIn("当前情绪", prompt)
        eng.set_persona("genki")
        self.assertEqual(eng.persona_id, "genki")
        self.assertIn("小艾", eng.system_prompt())
        self.assertTrue(eng.nonverbal_cues())

    def test_superbody_chat_injects_persona_and_tracks_emotion(self):
        from amika_ng.superbody import SuperMultimodal
        brain = _FakeBrain()
        sb = SuperMultimodal({
            "superbody": {"anthropomorphic": True, "persona": "amika", "auto_tools": False,
                          "inject_protocol": False, "human_chat": True},
        }, brain=brain)
        out = sb.chat("今天有点难过，想找你说说话", use_memory=False, persist=False, react=False)
        self.assertTrue(out["ok"])
        sys_msg = brain.messages[0][0]["content"]
        self.assertIn("人格设定", sys_msg)
        self.assertIn("当前情绪", sys_msg)
        self.assertIn("persona", out)
        self.assertEqual(out["persona"]["emotion"], "sad")
        sb.set_persona("professional")
        self.assertEqual(sb.status()["persona"]["persona"]["id"], "professional")
        self.assertIn("persona", sb.status()["capabilities"])

    def test_selfchat_uses_persona_engine(self):
        from amika_ng.selfchat import HumanLikeChat
        chat = HumanLikeChat(persona_id="amika")
        r = chat.reply("我今天好开心，答辩通过啦！")
        self.assertTrue(r["ok"])
        self.assertIn("persona", chat.status())
        self.assertEqual(r["emotion"], "happy")

    def test_persona_state_persistence_and_digitalhuman_ndarray(self):
        import tempfile, os
        from amika_ng.selfmodel.persona import PersonaEngine
        from amika_ng import digitalhuman as dh
        eng = PersonaEngine("amika")
        eng.observe_turn("今天考试好累好焦虑，想哭", "我在呢")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "persona_state.json")
            eng.save_json(path)
            loaded = PersonaEngine.load_json(path)
            self.assertEqual(loaded.persona_id, "amika")
            self.assertEqual(loaded.emotion.dominant(), "sad")
            self.assertIsInstance(loaded.emotion.probs, np.ndarray)
            self.assertEqual(loaded.emotion.probs.shape, (len(EMOTIONS),))
            self.assertAlmostEqual(float(loaded.emotion.probs.sum()), 1.0, places=4)
        vec = dh.infer_emotion_ndarray("太棒了，好开心！")
        self.assertIsInstance(vec, np.ndarray)
        self.assertEqual(vec.shape, (len(EMOTIONS),))
        self.assertEqual(dh.get_character("longnv")["persona_id"], "amika")
        self.assertIn("ndarray", dh.get_character("fairy")["emotion_backend"])


if __name__ == "__main__":
    unittest.main()