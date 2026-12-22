"""0.7.0 龙女桌宠：动作系统与无翼龙女特征自检。"""
import unittest

from amika_ng.live2d import ACTIONS, ACTION_DURATIONS, ACTION_LABELS, CompanionState
from amika_ng.live2d_3d import Software3DRenderer


class DragonGirlActionTests(unittest.TestCase):
    def test_action_manifest(self):
        for name in ("walk", "jump", "wave", "nod", "shake", "look", "dance", "fly",
                     "stretch", "shy", "spin", "think", "bow", "tail_wag"):
            self.assertIn(name, ACTIONS)
            self.assertIn(name, ACTION_DURATIONS)
            self.assertIn(name, ACTION_LABELS)
        self.assertNotIn("wing_flap", ACTIONS)

    def test_companion_action_lifecycle(self):
        st = CompanionState()
        self.assertTrue(st.do_action("wave"))
        self.assertFalse(st.do_action("not_an_action"))
        snap = st.snapshot()
        self.assertEqual(snap["action"], "wave")
        self.assertIn("action_progress", snap)
        st.action_until = st.t + 0.01
        st.tick(0.05)
        self.assertEqual(st.action, "idle")
        self.assertTrue(st.do_action("idle"))

    def test_dragon_girl_mesh_has_no_wings_and_qinglong_hair(self):
        r = Software3DRenderer()
        parts = set(r.parts)
        self.assertNotIn("wing_l", parts)
        self.assertNotIn("wing_r", parts)
        self.assertIn("hair", parts)
        self.assertIn("tail", parts)
        self.assertIn("arm_l", parts)
        self.assertIn("leg_r", parts)
        # 0.23.0 东方青龙：墨蓝黑长发（偏暗，蓝色通道略高于红色）
        hair_idx = r._pidx["hair"]
        cols = r.colors[hair_idx]
        self.assertTrue(all(float(c[0]) < 0.40 and float(c[2]) >= float(c[0]) for c in cols))

    def test_renderer_supports_every_action(self):
        r = Software3DRenderer()
        base = {"phase": 1.2, "state": "idle", "mouth": 0.2, "blink": 0.0, "expression": "neutral"}
        for a in ACTIONS:
            img = r.render(180, 160, {**base, "action": a, "action_t": 0.4,
                                      "action_duration": max(0.5, ACTION_DURATIONS.get(a, 1.0)),
                                      "action_progress": 0.3})
            self.assertEqual(img.shape, (160, 180, 3))
            self.assertGreater(int(img.std()), 3, a)


if __name__ == "__main__":
    unittest.main()
