"""实时采集辅助函数测试（不触碰真实声卡）。"""
import unittest

import numpy as np

from amika_ng.interpret.capture import (
    AudioDevice, ensure_com_initialized, float_frames_to_pcm16, select_device,
)


class DeviceSelectTests(unittest.TestCase):
    def setUp(self):
        self.devices = [
            AudioDevice("1", "扬声器 (Realtek(R) Audio)", "loopback", True, "", 48000, 2),
            AudioDevice("2", "耳机 (USB Audio)", "loopback", False, "", 48000, 2),
            AudioDevice("9", "麦克风阵列 (Realtek(R) Audio)", "input", True, "", 48000, 1),
        ]

    def test_auto_picks_default(self):
        self.assertEqual(select_device(self.devices, "auto").id, "1")
        self.assertEqual(select_device(self.devices, "").id, "1")
        self.assertEqual(select_device(self.devices, None).id, "1")

    def test_off_returns_none(self):
        for key in ("off", "none", "disabled", "关闭"):
            self.assertIsNone(select_device(self.devices, key))

    def test_match_by_id_name_and_substring(self):
        self.assertEqual(select_device(self.devices, "2").name, "耳机 (USB Audio)")
        self.assertEqual(select_device(self.devices, "耳机 (USB Audio)").id, "2")
        self.assertEqual(select_device(self.devices, "usb").id, "2")
        self.assertEqual(select_device(self.devices, "麦克风").id, "9")
        self.assertIsNone(select_device(self.devices, "不存在的设备"))

    def test_empty_list(self):
        self.assertIsNone(select_device([], "auto"))
        self.assertIsNone(select_device([], "x"))


class ConvertTests(unittest.TestCase):
    def test_mono_float_to_pcm16(self):
        frames = np.array([0.5, -0.5, 1.0, -1.0], dtype=np.float32)
        pcm = float_frames_to_pcm16(frames.tobytes(), 1)
        out = np.frombuffer(pcm, dtype=np.int16)
        # astype(int16) 向零截断：0.5*32767=16383.5 → 16383；-0.5*32767=-16383.5 → -16383
        self.assertEqual(out.tolist(), [16383, -16383, 32767, -32767])

    def test_stereo_is_mixed_mono(self):
        frames = np.array([[0.5, -0.5], [1.0, 1.0], [-0.5, -0.5], [0.25, 0.75]], dtype=np.float32)
        pcm = float_frames_to_pcm16(frames.tobytes(), 2)
        out = np.frombuffer(pcm, dtype=np.int16)
        self.assertEqual(len(out), 4)
        self.assertEqual(int(out[0]), 0)       # (0.5 + -0.5)/2 = 0
        self.assertEqual(int(out[1]), 32767)   # 1.0
        self.assertEqual(int(out[2]), -16383)  # -0.5（向零截断）
        self.assertEqual(int(out[3]), 16383)   # 0.5

    def test_clipping(self):
        frames = np.array([2.0, -2.0], dtype=np.float32)
        out = np.frombuffer(float_frames_to_pcm16(frames.tobytes(), 1), dtype=np.int16)
        self.assertEqual(out.tolist(), [32767, -32767])

    def test_non_contiguous_stereo_ndarray(self):
        # soundcard 的 record() 会返回非连续视图；这里模拟 arr[::-1] / 切片
        base = np.arange(12, dtype=np.float32).reshape(6, 2) / 16.0
        view = base[::-1, :]
        self.assertFalse(view.flags["C_CONTIGUOUS"])
        pcm = float_frames_to_pcm16(view, 2)
        out = np.frombuffer(pcm, dtype=np.int16)
        self.assertEqual(len(out), 6)
        expected_mean = base[::-1, :].mean(axis=1) * 32767.0
        self.assertEqual(out.tolist(), expected_mean.astype(np.int16).tolist())

    def test_com_initializer_is_safe_to_call(self):
        ensure_com_initialized()  # 非 Windows 上直接 return；Windows 上重复初始化也无害


if __name__ == "__main__":
    unittest.main()