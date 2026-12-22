"""0.23.0：东方青龙 · 真人感小龙女 3D 形象与融合助手测试。"""
from __future__ import annotations

import unittest

import numpy as np


class QinglongAvatarTests(unittest.TestCase):
    def test_realistic_proportions_and_palette(self):
        from amika_ng import live2d_3d as L
        mesh = L.build_character("medium")
        names = mesh.bone_names
        bone_ids = np.array([names[int(b)] for b in mesh.bone])
        V = mesh.verts
        self.assertEqual(V.dtype.kind, "f")
        self.assertEqual(V.shape[1], 3)
        # 头部（含龙角/刘海）横向宽度明显小于双臂展开宽度
        head_mask = np.array([(b == "head" or b == "ahoge" or b.startswith("hair_")) for b in bone_ids.tolist()], dtype=bool)
        head_x = V[head_mask, 0]
        all_x = V[:, 0]
        self.assertLess(float(head_x.max() - head_x.min()), 0.75 * float(all_x.max() - all_x.min()))
        # 真人比例：总高度 >= 2.9（拉长腿部）
        self.assertGreater(float(V[:, 1].max() - V[:, 1].min()), 2.9)
        # 东方青龙配色：墨蓝黑发（暗）、青玉色（蓝绿通道高于红色）
        hair_cols = mesh.colors[mesh.parts == "hair"]
        self.assertLess(float(hair_cols[:, 0].mean()), 0.30)
        self.assertGreater(float((mesh.colors[:, 2] > mesh.colors[:, 0] + 0.10).mean()), 0.10)
        # 法线单位化（纯 Python 校验，避免测试环境污染 numpy 归约）
        max_err = 0.0
        for row in mesh.normals.tolist():
            ln = sum(float(c) * float(c) for c in row) ** 0.5
            max_err = max(max_err, abs(ln - 1.0))
        self.assertLess(max_err, 0.01)

    def test_face_atlas_is_new_qinglong_atlas(self):
        from amika_ng import live2d_3d as L
        L._ATLAS_CACHE = None
        atlas = L.load_face_atlas()
        self.assertIsNotNone(atlas)
        self.assertEqual(atlas.shape, (4, 4, 512, 1024, 4))
        tile = atlas[0, 0].astype(np.float32)
        # 青玉虹膜：中心区域蓝绿通道明显高于红通道
        cy, cx = 256, 512
        # 找出贴图里最"青"的像素（虹膜）
        teal = (tile[:, :, 1] > tile[:, :, 0] + 18) & (tile[:, :, 2] > tile[:, :, 0] + 18) & (tile[:, :, 3] > 200)
        self.assertGreater(int(teal.sum()), 200, "应存在青玉色虹膜/龙纹像素")
        # 肤色为主
        skin = (tile[:, :, 0] > 200) & (tile[:, :, 1] > 170) & (tile[:, :, 2] > 150)
        self.assertGreater(float(skin.mean()), 0.5)

    def test_software_renderer_renders_qinglong(self):
        from amika_ng.live2d_3d import Software3DRenderer
        r = Software3DRenderer(region_h=260, detail="medium")
        snap = {"state": "idle", "expression": "happy", "mouth": 0.2, "blink": 0.0, "t": 0.0,
                "action": "idle", "gaze_x": 0.0, "gaze_y": 0.0}
        img = r.render_rgba(200, 260, snap)
        self.assertEqual(img.shape, (260, 200, 4))
        alpha = img[:, :, 3]
        self.assertGreater(int((alpha > 10).sum()), 2000, "人物应被渲染出来")
        # 人物主体色彩偏青龙青蓝（存在较多蓝>红的像素）
        opaque = img[alpha > 200][:, :3].astype(np.int32)
        self.assertGreater(float(((opaque[:, 2] > opaque[:, 0] + 10)).mean()), 0.12)

    def test_digitalhuman_longnv_updated(self):
        from amika_ng import digitalhuman as dh
        ch = dh.get_character("longnv")
        self.assertIn("青龙", ch["style"] + ch["title"])
        self.assertTrue(ch["hair"].lower() in ("#121e2c",))
        st = dh.build_state(ch, text="太棒了！我成功了！", speaking=True)
        self.assertEqual(st["emotion"], "happy")
        self.assertTrue(st["visemes"])


if __name__ == "__main__":
    unittest.main()