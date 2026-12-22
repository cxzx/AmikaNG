import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import os
import unittest
from unittest import mock

from amika_ng.hardware import GpuInfo, HardwareProfile, NpuInfo, _classify_gpu, _npu_runtime_for, _vendor_of, detect_hardware


class TestGpuClassification(unittest.TestCase):
    def test_nvidia_discrete(self):
        self.assertEqual(_vendor_of("NVIDIA GeForce GTX 1060 3GB"), "nvidia")
        self.assertEqual(_classify_gpu("NVIDIA GeForce GTX 1060 3GB", "nvidia", 3072), "discrete")

    def test_amd_discrete_and_integrated(self):
        self.assertEqual(_vendor_of("AMD Radeon RX 6600"), "amd")
        self.assertEqual(_classify_gpu("AMD Radeon RX 6600", "amd", 8192), "discrete")
        self.assertEqual(_vendor_of("AMD Radeon(TM) Graphics"), "amd")
        self.assertEqual(_classify_gpu("AMD Radeon(TM) Graphics", "amd", 512), "integrated")
        self.assertEqual(_classify_gpu("AMD Radeon Vega 8 Graphics", "amd", 512), "integrated")

    def test_intel_integrated_and_arc(self):
        self.assertEqual(_vendor_of("Intel(R) UHD Graphics 620"), "intel")
        self.assertEqual(_classify_gpu("Intel(R) UHD Graphics 620", "intel", 128), "integrated")
        self.assertEqual(_classify_gpu("Intel(R) Arc(TM) A770 Graphics", "intel", 8192), "discrete")

    def test_profile_picks_discrete_for_llm_and_integrated_for_vision(self):
        hw = HardwareProfile(8, 16000, 9000, [
            GpuInfo("Intel(R) UHD Graphics 620", 128, 128, "registry", "intel", "integrated"),
            GpuInfo("NVIDIA GeForce GTX 1060 3GB", 3072, 2800, "nvidia-smi", "nvidia", "discrete"),
        ])
        self.assertEqual(hw.best_gpu().name, "NVIDIA GeForce GTX 1060 3GB")
        self.assertEqual(hw.vision_gpu().name, "Intel(R) UHD Graphics 620")
        self.assertEqual(hw.vision_backend_hint(), "openvino")
        data = hw.to_dict()
        self.assertEqual(data["vision_plan"]["kind"], "integrated")
        self.assertEqual(data["vision_plan"]["backend"], "openvino")

    def test_amd_igpu_uses_directml_hint(self):
        hw = HardwareProfile(8, 16000, 9000, [
            GpuInfo("AMD Radeon RX 6600", 8192, 8000, "registry", "amd", "discrete"),
            GpuInfo("AMD Radeon(TM) Graphics", 512, 512, "registry", "amd", "integrated"),
        ])
        self.assertEqual(hw.best_gpu().name, "AMD Radeon RX 6600")
        self.assertEqual(hw.vision_gpu().name, "AMD Radeon(TM) Graphics")
        self.assertEqual(hw.vision_backend_hint(), "directml")

    def test_no_integrated_falls_back_to_cpu_for_vision(self):
        hw = HardwareProfile(8, 16000, 9000, [
            GpuInfo("NVIDIA GeForce GTX 1060 3GB", 3072, 2800, "nvidia-smi", "nvidia", "discrete"),
        ])
        self.assertIsNone(hw.vision_gpu())
        self.assertEqual(hw.vision_backend_hint(), "cpu")

    def test_npu_env_detection_and_plan(self):
        env = {
            "AMIKA_NG_GPU_VRAM_MB": "3072",
            "AMIKA_NG_GPU_NAME": "NVIDIA GeForce GTX 1060 3GB",
            "AMIKA_NG_NPU_NAME": "Intel(R) AI Boost",
            "AMIKA_NG_NPU_VENDOR": "intel",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            hw = detect_hardware()
        self.assertEqual(len(hw.npus), 1)
        npu = hw.best_npu()
        self.assertEqual(npu.name, "Intel(R) AI Boost")
        self.assertEqual(npu.vendor, "intel")
        self.assertEqual(npu.runtime, "openvino")
        self.assertEqual(hw.npu_backend_hint(), "openvino")
        data = hw.to_dict()
        self.assertTrue(data["npu_plan"]["available"])
        self.assertEqual(data["npu_plan"]["runtime"], "openvino")
        self.assertEqual(data["npus"][0]["vendor"], "intel")

    def test_npu_runtime_hints_for_vendors(self):
        self.assertEqual(_npu_runtime_for("intel"), "openvino")
        self.assertEqual(_npu_runtime_for("amd"), "ryzenai")
        self.assertEqual(_npu_runtime_for("qualcomm"), "qnn")
        self.assertEqual(_npu_runtime_for("huawei"), "cann")
        self.assertEqual(_npu_runtime_for("other"), "onnxruntime")
        hw = HardwareProfile(8, 16000, 9000, [], [
            NpuInfo("Qualcomm Hexagon NPU", "qualcomm", "test", "qnn"),
        ])
        self.assertEqual(hw.npu_backend_hint(), "qnn")

    def test_no_npu_plan(self):
        hw = HardwareProfile(8, 16000, 9000, [], [])
        self.assertIsNone(hw.best_npu())
        self.assertEqual(hw.npu_backend_hint(), "")
        data = hw.to_dict()
        self.assertFalse(data["npu_plan"]["available"])
        self.assertIsNone(data["npu_plan"]["runtime"])

    def test_env_override_detects(self):
        env = {
            "AMIKA_NG_GPU_VRAM_MB": "3072",
            "AMIKA_NG_GPU_FREE_MB": "2700",
            "AMIKA_NG_GPU_NAME": "NVIDIA GeForce GTX 1060 3GB",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            hw = detect_hardware()
            self.assertTrue(hw.gpus)
            gpu = hw.best_gpu()
            self.assertEqual(gpu.name, "NVIDIA GeForce GTX 1060 3GB")
            self.assertEqual(gpu.vram_total_mb, 3072.0)
            self.assertEqual(gpu.vram_free_mb, 2700.0)
            self.assertEqual(gpu.vendor, "nvidia")
            self.assertEqual(gpu.kind, "discrete")


if __name__ == "__main__":
    unittest.main()