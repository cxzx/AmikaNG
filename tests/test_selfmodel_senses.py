"""耳朵/声音/眼睛并入 NumPy 主核：主核导出、兼容薄入口与基础行为测试。"""
import tempfile
import unittest
import wave
from pathlib import Path

import amika_ng  # noqa: F401  先挂载私有 numpy
import numpy as np

from amika_ng import vision, vision_engine
from amika_ng.interpret import capture, tts
from amika_ng.selfmodel import ears, sound, eyes, eye_capture, vision_ops


class SelfModelSensesTests(unittest.TestCase):
    def test_compat_wrappers_share_core_objects(self):
        self.assertIs(capture.AudioDevice, ears.AudioDevice)
        self.assertIs(capture.CaptureError, ears.CaptureError)
        self.assertIs(capture.capture_blocks, ears.capture_blocks)
        self.assertIs(capture.float_frames_to_pcm16, ears.float_frames_to_pcm16)
        self.assertIs(tts.PiperTts, sound.PiperTts)
        self.assertIs(tts.TtsError, sound.TtsError)
        self.assertIs(tts.wav_levels, sound.wav_levels)
        self.assertIs(tts.play_wav, sound.play_wav)
        self.assertIs(vision_engine.analyze_image, eyes.analyze_image)
        self.assertIs(vision_engine.decode_bytes, eyes.decode_bytes)
        self.assertIs(vision_engine._decode_with_core, eyes._decode_with_core)
        self.assertIs(vision.ImageFrame, eye_capture.ImageFrame)
        self.assertIs(vision.analyze_frame, eye_capture.analyze_frame)
        self.assertIs(vision.COLOR_NAMES, vision_ops.COLOR_NAMES)
        self.assertIs(vision._nearest_color, vision_ops.nearest_color)
        # 旧重复实现名不应重新出现
        for name in ("_load_png", "_load_bmp", "_JBitReader", "_idct_block"):
            self.assertFalse(hasattr(vision_engine, name), name)

    def test_ears_device_select_and_float_pcm(self):
        devs = [
            ears.AudioDevice("1", "扬声器", "loopback", True, "", 48000, 2),
            ears.AudioDevice("9", "麦克风阵列", "input", True, "", 48000, 1),
        ]
        self.assertEqual(ears.select_device(devs, "auto").id, "1")
        self.assertEqual(ears.select_device(devs, "麦克风").id, "9")
        self.assertIsNone(ears.select_device(devs, "关闭"))
        frames = np.array([[0.5, -0.5], [1.0, 1.0]], dtype=np.float32)
        pcm = ears.float_frames_to_pcm16(frames, 2)
        out = np.frombuffer(pcm, dtype=np.int16)
        self.assertEqual(out.tolist(), [0, 32767])
        self.assertEqual(ears._resample_pcm16(pcm, 16000, 16000)[0], pcm)

    def test_sound_helpers_and_wav_levels(self):
        self.assertEqual(sound.normalize_lang("zh_cn"), "zh-CN")
        self.assertEqual(sound.normalize_lang("ru_RU"), "ru-RU")
        self.assertEqual(sound.clean_text("**你好** [链接](http://x)"), "你好 链接")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tone.wav"
            frames = int(16000 * 0.1)
            data = np.zeros(frames, dtype=np.int16)
            data[: frames // 2] = 16384
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(data.tobytes())
            levels = sound.wav_levels(p, fps=20)
            self.assertEqual(len(levels), 2)
            self.assertGreater(levels[0], 0.0)
            self.assertGreaterEqual(max(levels), 0.0)
            self.assertLessEqual(max(levels), 1.0)

    def test_eyes_decode_analyze_and_frame_capture_primitives(self):
        png = eyes.make_test_image("text", width=180, height=110)
        img = eyes.decode_bytes(png, "<test-png>")
        self.assertEqual((img.width, img.height, img.fmt), (180, 110, "PNG"))
        res = eyes.analyze_image(png)
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(res["classification"], "text")
        self.assertTrue(res["has_text"])
        self.assertIn("文字", eyes.describe_image(png))
        raw = bytes([40, 80, 120]) * (12 * 16)
        f1 = eye_capture.ImageFrame(16, 12, raw)
        f2 = eye_capture.ImageFrame(16, 12, bytes([80, 80, 120]) * (12 * 16))
        stats = eye_capture.analyze_frame(f1)
        self.assertIn("brightness", stats)
        self.assertGreaterEqual(eye_capture.motion_score(f1, f2), 0.0)
        self.assertTrue(eye_capture.describe_stats(stats, 0.0))
        with tempfile.TemporaryDirectory() as td:
            bmp = Path(td) / "f.bmp"
            f1.save_bmp(bmp)
            loaded = eye_capture.ImageFrame.load_bmp(bmp)
            self.assertEqual((loaded.width, loaded.height, loaded.rgb), (16, 12, raw))

    def test_status_reports_ears_sound_eyes(self):
        from amika_ng.selfmodel_toolbox_cli import _action_status
        import argparse, io, json
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(_action_status(argparse.Namespace(json=True)), 0)
        status = json.loads(buf.getvalue())
        caps = status["capabilities"]
        for key in ("ears", "sound", "eyes", "long_term_memory"):
            self.assertIn(key, caps)
        import re as _re
        _m = _re.search(r"all (\d+) selfmodel modules", caps["core_modules"])
        self.assertIsNotNone(_m)
        self.assertGreaterEqual(int(_m.group(1)), 60)


if __name__ == "__main__":
    unittest.main()