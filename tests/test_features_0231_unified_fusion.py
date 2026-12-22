"""0.23.1：同一化身 · 全端融合测试（自然语言控制、跨端状态机、角色配色与配置同步）。"""
from __future__ import annotations

import unittest


class NaturalAvatarCommandTests(unittest.TestCase):
    def test_parse_character_emotion_status(self):
        from amika_ng.dh_fusion import parse_natural_avatar_command as parse
        self.assertEqual(parse("换成职业形象"), {"intent": "character", "character": "professional"})
        self.assertEqual(parse("回到小龙女"), {"intent": "character", "character": "longnv"})
        self.assertEqual(parse("笑一个"), {"intent": "emotion", "emotion": "happy"})
        self.assertEqual(parse("害羞一下"), {"intent": "emotion", "emotion": "shy"})
        self.assertEqual(parse("融合状态"), {"intent": "status"})
        self.assertEqual(parse("你是谁"), {"intent": "status"})

    def test_does_not_hijack_creative_requests_or_commands(self):
        from amika_ng.dh_fusion import parse_natural_avatar_command as parse
        self.assertIsNone(parse("帮我写一段开心一点的文案"))
        self.assertIsNone(parse("/数字人 状态"))
        self.assertIsNone(parse("今天天气怎么样"))
        self.assertIsNone(parse(""))


class UnifiedAvatarManifestTests(unittest.TestCase):
    def test_manifest_covers_all_surfaces_and_character_library(self):
        from amika_ng.dh_fusion import unified_avatar_manifest
        m = unified_avatar_manifest({"ui": {"character": "longnv"}})
        self.assertTrue(m["ok"])
        self.assertTrue(m["unified"])
        self.assertEqual(m["engine"], "unified-avatar")
        ids = [s["id"] for s in m["surfaces"]]
        for sid in ("desktop", "web", "tk", "console"):
            self.assertIn(sid, ids)
        self.assertEqual(m["character"]["id"], "longnv")
        self.assertGreaterEqual(len(m["characters"]), 3)
        self.assertTrue(m["natural_language"])
        self.assertIn("/数字人 状态", m["commands"])


class DigitalHumanFusionNaturalTests(unittest.TestCase):
    def test_handle_natural_language_switches_character_and_expression(self):
        from amika_ng.dh_fusion import DigitalHumanFusion
        from amika_ng.live2d import CompanionState
        cfg = {}
        st = CompanionState()
        br = DigitalHumanFusion(cfg, state=st)
        r = br.handle_natural_language("换成职业形象")
        self.assertTrue(r["ok"])
        self.assertEqual(br.character["id"], "professional")
        # 即使配置里原本没有 ui 字典，也会写入当前角色
        self.assertEqual(cfg["ui"]["character"], "professional")
        r2 = br.handle_natural_language("笑一个")
        self.assertTrue(r2["ok"])
        self.assertEqual(br.emotion, "happy")
        self.assertEqual(st.expression, "happy")
        r3 = br.handle_natural_language("融合状态")
        self.assertTrue(r3["ok"])
        self.assertIn("全端融合", r3["text"])
        self.assertIsNone(br.handle_natural_language("帮我写一段开心一点的文案"))


class CrossUIUnifiedAvatarTests(unittest.TestCase):
    def test_palette_follows_character_library(self):
        from amika_ng import crossui, digitalhuman as dh
        p = crossui.palette_for({"ui": {"character": "longnv"}})
        ch = dh.CHARACTERS["longnv"]
        self.assertEqual(p["hair"], ch["hair"])
        self.assertEqual(p["horn"], ch["horn"])
        self.assertEqual(p["skin"], ch["skin"])
        self.assertIn("skin", crossui.PALETTE)

    def test_crossui_companion_uses_same_fusion_state_machine(self):
        from amika_ng import crossui
        from amika_ng.live2d import CompanionState
        cfg = {"ui": {"character": "longnv"}}
        events = []
        comp = crossui._Companion(config=cfg, say_cb=lambda t: events.append(("say", t)),
                                  action_cb=lambda a: events.append(("act", a)))
        self.assertIsInstance(comp.state, CompanionState)
        self.assertIsNotNone(comp.dh_fusion)
        comp.say("太棒了！我成功了！", duration=1.0)
        self.assertEqual(comp.state.expression, "happy")
        self.assertEqual(comp.dh_fusion.emotion, "happy")
        self.assertTrue(any(e[0] == "say" for e in events))
        comp.tick(0.05)
        self.assertIn("fusion", comp.status())
        self.assertTrue(comp.status()["unified_avatar"])
        self.assertEqual(comp.set_digital_human_character("fairy")["id"], "fairy")


class AssistantNaturalFusionTests(unittest.TestCase):
    def _assistant(self):
        from amika_ng import crossui
        from amika_ng.pet_assistant import PetAssistant
        cfg = {"ui": {"character": "longnv"}}
        comp = crossui._Companion(config=cfg)
        return PetAssistant(cfg, companion=comp, auto_speak=False), comp

    def test_plain_language_avatar_control(self):
        asst, comp = self._assistant()
        r = asst.handle("换成职业形象")
        self.assertTrue(r["ok"])
        self.assertEqual(r["kind"], "avatar")
        self.assertEqual(comp.dh_fusion.character["id"], "professional")
        r2 = asst.handle("回到小龙女")
        self.assertTrue(r2["ok"])
        self.assertEqual(comp.dh_fusion.character["id"], "longnv")
        r3 = asst.handle("融合状态")
        self.assertTrue(r3["ok"])
        self.assertIn("全端融合", r3["text"])

    def test_slash_status_and_character_commands_work_on_crossui(self):
        asst, comp = self._assistant()
        r = asst.handle("/数字人 状态")
        self.assertTrue(r["ok"], r.get("text"))
        self.assertIn("全端融合", r["text"])
        self.assertIn("窗口运行", r["text"])
        r2 = asst.handle("/数字人 切换 fairy")
        self.assertTrue(r2["ok"])
        self.assertEqual(comp.dh_fusion.character["id"], "fairy")


if __name__ == "__main__":
    unittest.main()