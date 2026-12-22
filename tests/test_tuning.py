"""安装 / 首次运行时按电脑配置自动调优（tuning）测试。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.hardware import GpuInfo, HardwareProfile, NpuInfo
from amika_ng.tuning import apply_tuning, compute_tuning, format_tuning_text, hardware_summary


def hw(cpu=8, ram_mb=16384, *gpus, npus=()):
    return HardwareProfile(cpu, float(ram_mb), float(ram_mb), list(gpus), list(npus))


GTX1050 = GpuInfo("NVIDIA GeForce GTX 1050", 3072, 2900, "nvidia-smi", "nvidia", "discrete")
UHD630 = GpuInfo("Intel(R) UHD Graphics 630", 0, 0, "registry", "intel", "integrated")
RTX4080 = GpuInfo("NVIDIA GeForce RTX 4080", 16384, 12000, "nvidia-smi", "nvidia", "discrete")
RX6600 = GpuInfo("AMD Radeon RX 6600", 8192, 7000, "registry", "amd", "discrete")


class ComputeTuningTests(unittest.TestCase):
    def test_3gb_gpu_16gb_ram_profile(self):
        r = compute_tuning(hw(8, 16384, GTX1050, UHD630))
        s = r["settings"]
        self.assertEqual(s["local.n_ctx"], 4096)
        self.assertEqual(s["local.n_threads"], 6)
        self.assertEqual(s["local.n_batch"], 512)
        self.assertEqual(s["local.vram_reserve_mb"], 800)
        self.assertEqual(s["interpret.asr.threads"], 4)
        self.assertEqual(s["ui.winml_provider"], "auto")
        self.assertEqual(r["hardware"]["best_gpu"]["name"], "NVIDIA GeForce GTX 1050")
        self.assertEqual(r["hardware"]["best_gpu"]["vram_mb"], 3072.0)
        self.assertTrue(r["hardware"]["has_integrated_gpu"])
        self.assertFalse(r["hardware"]["npu"])
        self.assertTrue(r["recommended_model"])

    def test_big_gpu_gets_larger_context_and_batch(self):
        s = compute_tuning(hw(16, 32768, RTX4080))["settings"]
        self.assertEqual(s["local.n_ctx"], 16384)
        self.assertEqual(s["local.n_batch"], 1024)
        self.assertEqual(s["local.n_threads"], 14)
        self.assertEqual(s["local.vram_reserve_mb"], 600)

    def test_8gb_gpu_mid_profile(self):
        s = compute_tuning(hw(8, 16000, RX6600))["settings"]
        self.assertEqual(s["local.n_ctx"], 8192)
        self.assertEqual(s["local.n_batch"], 512)

    def test_cpu_only_profile_uses_ram_for_context(self):
        s16 = compute_tuning(hw(8, 16384, UHD630))["settings"]
        s8 = compute_tuning(hw(4, 8192))["settings"]
        self.assertEqual(s16["local.n_ctx"], 4096)
        self.assertEqual(s8["local.n_ctx"], 2048)
        self.assertEqual(s8["local.n_threads"], 2)

    def test_npu_detected_shown_in_report(self):
        npu = NpuInfo("Intel NPU", "intel", "pnp", "openvino")
        r = compute_tuning(hw(12, 32768, UHD630, npus=[npu]))
        self.assertTrue(r["hardware"]["npu"])
        self.assertIn("NPU", " ".join(r["reasons"]))
        self.assertIn("NPU: 有", format_tuning_text(r))

    def test_format_text_lists_hardware_and_settings(self):
        text = format_tuning_text(compute_tuning(hw(8, 16384, GTX1050, UHD630)))
        for needle in ("【电脑配置自动检测】", "NVIDIA GeForce GTX 1050", "【自动调优】", "local.n_ctx = 4096",
                       "【推荐本地模型】"):
            self.assertIn(needle, text)


class ApplyTuningTests(unittest.TestCase):
    def test_apply_writes_config_preserving_user_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models").mkdir()
            (root / "config.json").write_text(json.dumps({
                "server": {"port": 5900},
                "local": {"model_id": "my-custom-model", "n_ctx": 1024},
                "ui": {"locale": "ru-RU"},
            }), encoding="utf-8")
            report = apply_tuning(root, hw=hw(8, 16384, GTX1050, UHD630))
            self.assertTrue(report["applied"])
            self.assertEqual(report["config_path"], str(root / "config.json"))
            data = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(data["server"]["port"], 5900)          # 用户设置保留
            self.assertEqual(data["ui"]["locale"], "ru-RU")
            self.assertEqual(data["local"]["model_id"], "my-custom-model")   # 已有模型选择不动
            self.assertEqual(data["local"]["n_ctx"], 4096)
            self.assertEqual(data["local"]["n_threads"], 6)
            self.assertEqual(data["interpret"]["asr"]["threads"], 4)
            self.assertEqual(data["interpret"]["vad"]["engine"], "auto")
            self.assertEqual(data["ui"]["winml_provider"], "auto")
            self.assertIn("tuning", data)
            self.assertTrue(data["tuning"]["auto"])
            self.assertIn("local.n_ctx", data["tuning"]["changes"])
            self.assertEqual(data["tuning"]["changes"]["local.n_ctx"]["from"], 1024)

    def test_dry_run_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = apply_tuning(root, hw=hw(8, 16384, GTX1050), dry_run=True)
            self.assertFalse(report["applied"])
            self.assertFalse((root / "config.json").exists())

    def test_apply_copies_example_config_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.example.json").write_text(json.dumps({"local": {"model_dir": "models"}}), encoding="utf-8")
            report = apply_tuning(root, hw=hw(8, 16384))
            self.assertTrue((root / "config.json").is_file())
            data = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(data["local"]["n_ctx"], 4096)
            self.assertTrue(report["applied"])


if __name__ == "__main__":
    unittest.main()