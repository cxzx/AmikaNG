"""vision_engine 解码收敛到 selfmodel.media 主核后的适配与去重校验。"""
import os
import tempfile
import unittest

import amika_ng  # noqa: F401  先挂载私有 numpy
import numpy as np

from amika_ng import vision, vision_engine as ve
from amika_ng.selfmodel import media, vision_ops


class VisionEngineCoreDecodeTests(unittest.TestCase):
    def test_vision_engine_delegates_to_core_decoders(self):
        # 旧的重复解码器已移除，统一走主核适配
        for name in ("_load_png", "_load_bmp", "_load_ppm", "_load_gif", "_load_jpeg",
                     "_JBitReader", "_idct_block", "_paeth"):
            self.assertFalse(hasattr(ve, name), name)
        self.assertTrue(hasattr(ve, "_decode_with_core"))

    def test_png_rgba_roundtrip_via_vision_engine(self):
        arr = np.zeros((6, 8, 4), dtype=np.uint8)
        arr[:, :, 0] = 200
        arr[:, :, 1] = 80
        arr[:, :, 2] = 20
        arr[:, :, 3] = 128
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "a.png")
            media.save_png(path, arr)
            data = open(path, "rb").read()
        img = ve.decode_bytes(data, "<png>")
        self.assertEqual((img.width, img.height, img.fmt, img.mode), (8, 6, "PNG", "RGBA"))
        self.assertEqual(img.rgb[:3], bytes([200, 80, 20]))
        self.assertIsNotNone(img.alpha)
        self.assertEqual(img.alpha[0], 128)

    def test_opaque_png_has_no_alpha_and_gray_expands_to_rgb(self):
        gray = np.arange(4, dtype=np.uint8).reshape(1, 4) * 20
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "g.png")
            media.save_png(path, gray)
            data = open(path, "rb").read()
        img = ve.decode_bytes(data)
        self.assertEqual((img.width, img.height, img.fmt, img.mode), (4, 1, "PNG", "RGB"))
        self.assertIsNone(img.alpha)
        self.assertEqual(len(img.rgb), 4 * 3)
        self.assertEqual(img.rgb[:3], bytes([0, 0, 0]))
        self.assertEqual(img.rgb[3:6], bytes([20, 20, 20]))

    def test_webp_lossless_decoded_by_vision_engine(self):
        arr = np.zeros((5, 7, 3), dtype=np.uint8)
        arr[:, :, 0] = 200
        arr[:, :, 1] = 40
        arr[:, :, 2] = 10
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "a.webp")
            media.save_webp_lossless(path, arr)
            data = open(path, "rb").read()
        img = ve.decode_bytes(data, "<webp>")
        self.assertEqual((img.width, img.height, img.fmt), (7, 5, "WEBP"))
        self.assertEqual(img.rgb[:3], bytes([200, 40, 10]))
        res = ve.analyze_image(data)
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(res.get("format"), "WEBP")

    def test_vision_color_table_shared_with_core(self):
        self.assertIs(vision.COLOR_NAMES, vision_ops.COLOR_NAMES)
        self.assertIs(vision._nearest_color, vision_ops.nearest_color)

    def test_empty_data_reports_error(self):
        with self.assertRaises(ve.VisionEngineError):
            ve.decode_bytes(b"")

    def test_image_understanding_delegated_to_core(self):
        # 旧的重复图像理解实现已移除，统一走主核 analyze_image_arrays
        for name in ("_sampled_pixels", "_dominant_colors", "_nearest_color_name",
                     "_hex_color", "_quant_key"):
            self.assertFalse(hasattr(ve, name), name)
        self.assertIs(ve.analyze_image_arrays, vision_ops.analyze_image_arrays)
        self.assertIs(ve.detect_scripts, vision_ops.detect_scripts)

    def test_core_blob_analysis_matches_engine(self):
        # 纯白图：主核与上层引擎判定一致
        rgb = bytes([255, 255, 255]) * (16 * 16)
        core = vision_ops.analyze_image_arrays(16, 16, rgb)
        self.assertEqual(core["classification"], "blank")
        self.assertEqual(core["blank_kind"], "white")
        self.assertEqual(core["stats"]["dominant"], "白色")
        self.assertEqual(len(core["dominant_colors"]), 1)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "w.png")
            media.save_png(path, np.full((16, 16, 3), 255, dtype=np.uint8))
            res = ve.analyze_image(path)
        self.assertTrue(res["ok"], res)
        for key in ("classification", "label", "confidence", "description", "blank",
                    "blank_kind", "has_text", "text_lines", "text_density",
                    "is_drawing", "is_photo", "dominant_colors", "stats"):
            self.assertEqual(res[key], core[key], key)

    def test_core_color_and_script_helpers(self):
        self.assertEqual(vision_ops.nearest_image_color(250, 250, 250), "白色")
        self.assertEqual(vision_ops.hex_color(255, 0, 16), "#ff0010")
        self.assertEqual(vision_ops.detect_scripts("世界")[0], "Han")
        self.assertIn("Han", vision_ops.detect_scripts("Hello 世界"))
        self.assertEqual(vision_ops.detect_scripts("Привет мир")[0], "Cyrillic")
        pixels, alphas, sw, sh, step = vision_ops.sample_pixels(
            4, 4, bytes([10, 20, 30]) * 16, bytes([0]) * 16, max_side=2)
        self.assertEqual(len(pixels), 4)
        self.assertEqual(len(alphas), 4)
        self.assertEqual((sw, sh, step), (2, 2, 2))


if __name__ == "__main__":
    unittest.main()