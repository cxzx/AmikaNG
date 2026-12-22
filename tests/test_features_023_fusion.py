"""0.23.0：原 Live2D/3D 桌面助手与自研数字人融合测试（纯状态机，无需开窗口）。"""
from __future__ import annotations

import unittest


class FusionBridgeTests(unittest.TestCase):
    def _bridge(self, **cfg):
        from amika_ng.dh_fusion import DigitalHumanFusion
        from amika_ng.live2d import CompanionState
        st = CompanionState()
        cfg.setdefault("ui", {"character": "longnv"})
        return DigitalHumanFusion(cfg, state=st), st

    def test_apply_speech_sets_emotion_expression_and_bubble(self):
        br, st = self._bridge()
        snap = br.apply_speech("太棒了！我成功了！", duration=2.0)
        self.assertTrue(snap["enabled"])
        self.assertEqual(snap["engine"], "live2d-desktop+digitalhuman")
        self.assertEqual(snap["emotion"], "happy")
        self.assertEqual(st.state, "speaking")
        self.assertEqual(st.expression, "happy")
        self.assertEqual(st.action, "wave")
        self.assertIn("太棒了", st.text)
        self.assertTrue(br.speaking)

    def test_tick_drives_viseme_mouth_then_returns_idle(self):
        br, st = self._bridge()
        br.apply_speech("你好呀，今天天气真不错。", duration=2.0)
        levels = []
        for _ in range(120):
            br.tick(0.05)
            st.tick(0.05)
            levels.append(st.mouth_level)
        self.assertTrue(any(v > 0.2 for v in levels), "口型时间线应驱动嘴部张开")
        self.assertFalse(br.speaking)
        self.assertEqual(st.mouth_level, 0.0)
        self.assertEqual(st.state, "idle")
        self.assertGreater(br.stats["viseme_frames"], 0)

    def test_external_tts_level_takes_over(self):
        br, st = self._bridge()
        br.apply_speech("你好呀，今天天气真不错。", duration=3.0)
        br.note_external_level(0.7)
        self.assertFalse(br.speaking)
        self.assertEqual(br.stats["external_takeovers"], 1)
        br.tick(0.05)
        self.assertEqual(st.mouth_level, 0.7)

    def test_character_switch_and_resolution(self):
        from amika_ng import digitalhuman as dh
        br, _ = self._bridge()
        ch = br.set_character("fairy")
        self.assertEqual(ch["id"], "fairy")
        self.assertEqual(br.character["id"], "fairy")
        # 中文名也能解析
        name = dh.CHARACTERS["professional"]["name"]
        ch2 = br.set_character(name)
        self.assertEqual(ch2["id"], "professional")
        self.assertIsNone(br.set_character("不存在的角色"))
        self.assertGreaterEqual(br.stats["character_switches"], 2)

    def test_set_expression_and_action(self):
        br, st = self._bridge()
        self.assertTrue(br.set_expression("surprised"))
        self.assertEqual(st.expression, "surprised")
        self.assertFalse(br.set_expression("nope"))
        self.assertTrue(br.do_action("dance"))
        self.assertEqual(st.action, "dance")
        self.assertFalse(br.do_action("not-an-action"))

    def test_status_line_contains_fused_info(self):
        br, _ = self._bridge()
        br.apply_speech("太棒了！我成功了！", duration=1.0)
        line = br.status_line()
        self.assertIn("数字人↔Live2D 融合", line)
        self.assertIn("开心", line)


class Live2DCompanionFusionTests(unittest.TestCase):
    def test_companion_auto_enables_fusion(self):
        from amika_ng.dh_fusion import DigitalHumanFusion
        from amika_ng.live2d import Live2DCompanion
        comp = Live2DCompanion({"ui": {"character": "longnv"}, "live2d": {"style": "2d"}})
        self.assertIsInstance(comp.dh_fusion, DigitalHumanFusion)
        comp.say("太棒了！我成功了！", duration=1.2)
        self.assertEqual(comp.state.expression, "happy")
        self.assertEqual(comp.state.state, "speaking")
        status = comp.status()
        self.assertEqual(status["fusion"], "live2d-desktop+digitalhuman")
        self.assertIn("digital_human", status)
        self.assertEqual(status["digital_human"]["character"]["id"], "longnv")
        # 切换角色后状态同步
        ch = comp.set_digital_human_character("professional")
        self.assertEqual(ch["id"], "professional")
        # 真实 TTS 包络接管口型
        comp.set_level(0.8)
        comp.dh_fusion.tick(0.05)
        self.assertEqual(comp.state.mouth_level, 0.8)

    def test_thinking_state_syncs_expression(self):
        from amika_ng.live2d import Live2DCompanion
        comp = Live2DCompanion({"ui": {"character": "longnv"}, "live2d": {"style": "2d"}})
        comp.set_state("thinking")
        self.assertEqual(comp.state.expression, "thinking")
        comp.set_state("error")
        self.assertEqual(comp.state.expression, "sad")


class DigitalHumanCommandTests(unittest.TestCase):
    def test_command_switch_expression_action_and_status(self):
        from amika_ng.live2d import Live2DCompanion
        from amika_ng.pet_assistant import PetAssistant
        comp = Live2DCompanion({"ui": {"character": "longnv"}, "live2d": {"style": "2d"}})
        pa = PetAssistant({"ui": {"character": "longnv"}}, companion=comp, auto_speak=False)
        r = pa._digitalhuman_command("切换 fairy")
        self.assertTrue(r["ok"])
        self.assertEqual(comp.dh_fusion.character["id"], "fairy")
        self.assertIn("已切换数字人角色", r["text"])
        r2 = pa._digitalhuman_command("表情 surprised")
        self.assertTrue(r2["ok"])
        self.assertEqual(comp.state.expression, "surprised")
        r3 = pa._digitalhuman_command("动作 dance")
        self.assertTrue(r3["ok"])
        self.assertEqual(comp.state.action, "dance")
        r4 = pa._digitalhuman_command("状态")
        self.assertIn("数字人↔Live2D 融合", r4["text"])
        self.assertIn("桌面状态", r4["text"])
        r5 = pa._digitalhuman_command("说 你好，我是艾米卡～")
        self.assertTrue(r5["ok"])
        self.assertEqual(comp.state.state, "speaking")
        r6 = pa._digitalhuman_command("切换 不存在")
        self.assertFalse(r6["ok"])


if __name__ == "__main__":
    unittest.main()