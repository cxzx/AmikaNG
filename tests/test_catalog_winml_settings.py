"""0.5.0 新模块测试：模型目录（catalog）、Windows ML 后端（winml）、设置中心纯逻辑（settings_ui）。"""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng import catalog, settings_ui
from amika_ng.backends import winml
from amika_ng.config import DEFAULT_CONFIG
from amika_ng.hardware import GpuInfo, HardwareProfile


def fake_hw(vram_mb=0, ram_mb=16000, threads=8, name="NVIDIA GeForce GTX 1050"):
    gpus = [GpuInfo(name, vram_mb, vram_mb, "test", "nvidia", "discrete")] if vram_mb else []
    hw = HardwareProfile(threads, ram_mb, 9000, gpus)
    return hw


class CatalogTests(unittest.TestCase):
    def test_by_id_and_unknown(self):
        self.assertEqual(catalog.by_id("qwen2.5-1.5b")["repo"], "Qwen2.5-1.5B-Instruct-GGUF")
        with self.assertRaises(KeyError):
            catalog.by_id("nope")

    def test_urls_match_files(self):
        for preset in catalog.CATALOG:
            self.assertEqual(len(preset["urls"]), len(preset["files"]))
            for url, name in zip(preset["urls"], preset["files"]):
                self.assertTrue(url.startswith("https://huggingface.co/Qwen/"))
                self.assertTrue(url.endswith("/" + name))

    def test_recommend_scales_with_hardware(self):
        self.assertEqual(catalog.recommend_model(fake_hw(0, 4000, 2))["model"]["id"], "qwen2.5-0.5b")
        self.assertEqual(catalog.recommend_model(fake_hw(0, 7000, 8))["model"]["id"], "qwen2.5-1.5b")   # 纯 CPU 约 6.8GB → 1.5B
        self.assertEqual(catalog.recommend_model(fake_hw(0, 16000, 8))["model"]["id"], "qwen2.5-3b")    # 纯 CPU 16GB→3B
        self.assertEqual(catalog.recommend_model(fake_hw(3072, 16000, 8))["model"]["id"], "qwen2.5-3b")
        self.assertEqual(catalog.recommend_model(fake_hw(8192, 32000, 16))["model"]["id"], "qwen2.5-7b")
        self.assertEqual(catalog.recommend_model(fake_hw(16384, 64000, 16))["model"]["id"], "qwen2.5-14b")
        self.assertEqual(catalog.recommend_model(fake_hw(24576, 64000, 16))["model"]["id"], "qwen2.5-32b")
        # 3GB 显存 + 内存不足 8GB → 不满足 3B，退回 1.5B
        self.assertEqual(catalog.recommend_model(fake_hw(3072, 6000, 8))["model"]["id"], "qwen2.5-0.5b")   # 内存不足 6GB → 兜底 0.5B
        self.assertEqual(catalog.recommend_model(fake_hw(3072, 7000, 8))["model"]["id"], "qwen2.5-1.5b")   # 3GB 独显 + 约 6.8GB → 1.5B

    def test_is_installed_requires_all_shards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / "models"
            models.mkdir()
            preset = catalog.by_id("qwen2.5-7b")
            for name in preset["files"]:
                with open(models / name, "wb") as fh:
                    fh.truncate(catalog.PER_SHARD_MIN_BYTES)
            self.assertTrue(catalog.is_installed(root, preset))
            self.assertEqual(catalog.installed_presets(root), ["qwen2.5-7b"])
            # 第 2 片被截断 → 不算安装完整
            (models / preset["files"][1]).write_bytes(b"x")
            self.assertFalse(catalog.is_installed(root, preset))
            self.assertEqual(catalog.installed_presets(root), [])

    def test_set_active_model_uses_stem_for_pool(self):
        cfg = {"local": {"model_path": "old.gguf", "model_id": "x"}}
        preset = catalog.by_id("qwen2.5-7b")
        catalog.set_active_model(cfg, preset)
        self.assertEqual(cfg["local"]["model_id"], "qwen2.5-7b")
        self.assertEqual(cfg["local"]["active_model"], "qwen2.5-7b-instruct-q4_k_m-00001-of-00002")
        self.assertEqual(cfg["local"]["model_path"], "")

    def test_download_file_resumable_http_range(self):
        payload = b"0123456789" * 200
        state = {"ranges": [], "mode": "range"}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                state["ranges"].append(rng)
                if rng and state["mode"] == "range":
                    start = int(rng.split("=")[1].split("-")[0])
                    body = payload[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                else:
                    body = payload
                    self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "m.bin"
                part = dest.with_name(dest.name + ".part")
                part.write_bytes(payload[:500])           # 模拟中断的半截文件
                seen = []
                catalog.download_file_resumable(f"http://127.0.0.1:{port}/m.bin", dest,
                                                min_bytes=100, progress=lambda d, t: seen.append((d, t)))
                self.assertEqual(dest.read_bytes(), payload)
                self.assertFalse(part.exists())
                self.assertEqual(state["ranges"], ["bytes=500-"])
                self.assertEqual(seen[-1], (len(payload), len(payload)))
                # 已存在且足够大 → 直接跳过，不再请求
                n = len(state["ranges"])
                catalog.download_file_resumable(f"http://127.0.0.1:{port}/m.bin", dest, min_bytes=100)
                self.assertEqual(len(state["ranges"]), n)
                # 服务器不支持续传（返回 200）→ 从头下载覆盖
                state["mode"] = "full"
                part.write_bytes(b"garbage")
                dest.unlink()
                catalog.download_file_resumable(f"http://127.0.0.1:{port}/m.bin", dest, min_bytes=100)
                self.assertEqual(dest.read_bytes(), payload)
        finally:
            srv.shutdown()
            srv.server_close()


class WinmlTests(unittest.TestCase):
    def test_provider_plan_orders_device_preferences(self):
        orig_avail, orig_env = winml.available_providers, os.environ.get(winml.PREFERENCE_ENV)
        avail = ["CPUExecutionProvider"]
        winml.available_providers = lambda: list(avail)
        try:
            os.environ[winml.PREFERENCE_ENV] = "auto"
            self.assertEqual(winml.provider_plan("auto"), [{"provider": "CPUExecutionProvider", "device": "cpu",
                                                             "reason": "auto: CPU always available"}])
            avail[:] = ["QNNExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
            self.assertEqual(winml.preferred_providers("auto"),
                             ["QNNExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"])
            self.assertEqual(winml.preferred_providers("gpu"), ["DmlExecutionProvider", "CPUExecutionProvider"])
            self.assertEqual(winml.preferred_providers("npu"), ["QNNExecutionProvider", "CPUExecutionProvider"])
            self.assertEqual(winml.preferred_providers("cpu"), ["CPUExecutionProvider"])
            avail[:] = ["DmlExecutionProvider", "CPUExecutionProvider"]
            self.assertEqual(winml.preferred_providers("npu"), ["CPUExecutionProvider"])
            self.assertEqual(winml.preferred_providers("cpu"), ["CPUExecutionProvider"])
            # 环境变量优先于配置文件
            os.environ[winml.PREFERENCE_ENV] = "cpu"
            self.assertEqual(winml.preference(), "cpu")
            os.environ.pop(winml.PREFERENCE_ENV, None)
            winml._config_preference = lambda: "gpu"
            self.assertEqual(winml.preference(), "gpu")
        finally:
            winml.available_providers = orig_avail
            if orig_env is None:
                os.environ.pop(winml.PREFERENCE_ENV, None)
            else:
                os.environ[winml.PREFERENCE_ENV] = orig_env

    def test_status_shape_without_runtime(self):
        orig = winml.onnxruntime_available
        winml.onnxruntime_available = lambda: False
        try:
            st = winml.status("auto")
            self.assertFalse(st["ok"])
            self.assertTrue(st["available"] is False)
            self.assertEqual(st["plan"], [])
            self.assertIn("onnxruntime", st["error"])
            self.assertIn("windows_build", st["windows"])
        finally:
            winml.onnxruntime_available = orig

    def test_windows_build_detected(self):
        self.assertGreaterEqual(winml.windows_build(), 0)


class SettingsLogicTests(unittest.TestCase):
    def test_default_form_is_local_mode(self):
        form = settings_ui.form_from_config(DEFAULT_CONFIG)
        self.assertEqual(form["mode"], "local")
        self.assertEqual(form["language"], "auto")
        self.assertEqual(form["vad_engine"], "auto")
        self.assertEqual(form["winml_provider"], "auto")

    def test_apply_form_switches_to_api_and_back(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        form = settings_ui.form_from_config(cfg)
        form.update({"mode": "api", "base_url": "https://api.example.com/v1/", "api_key": "sk-test",
                     "api_model": "my-model", "timeout_s": "60", "language": "ru-RU", "vad_engine": "energy",
                     "winml_provider": "cpu"})
        settings_ui.apply_form(cfg, form)
        names = [p["name"] for p in cfg["providers"]]
        self.assertEqual(names[:2], ["local", "api"])
        api = next(p for p in cfg["providers"] if p["name"] == "api")
        self.assertTrue(api["enabled"])
        self.assertEqual(api["base_url"], "https://api.example.com/v1/")
        self.assertEqual(api["api_key"], "sk-test")
        self.assertNotIn("api_key_env", api)
        self.assertFalse(next(p for p in cfg["providers"] if p["name"] == "local")["enabled"])
        self.assertEqual(cfg["ui"]["locale"], "ru-RU")
        self.assertEqual(cfg["ui"]["winml_provider"], "cpu")
        self.assertEqual(cfg["interpret"]["vad"]["engine"], "energy")
        # 二次读取：模式保持 api
        form2 = settings_ui.form_from_config(cfg)
        self.assertEqual(form2["mode"], "api")
        self.assertEqual(form2["api_key"], "sk-test")
        # 切回本地：api 保留地址但禁用；key 清空后不再保留旧 api_key
        form2.update({"mode": "local", "api_key": ""})
        settings_ui.apply_form(cfg, form2)
        self.assertTrue(next(p for p in cfg["providers"] if p["name"] == "local")["enabled"])
        api = next(p for p in cfg["providers"] if p["name"] == "api")
        self.assertFalse(api["enabled"])
        self.assertNotIn("api_key", api)
        self.assertEqual(api["base_url"], "https://api.example.com/v1/")
        self.assertEqual(settings_ui.form_from_config(cfg)["mode"], "local")

    def test_apply_form_invalid_values_fall_back(self):
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        settings_ui.apply_form(cfg, {"mode": "weird", "language": "xx", "vad_engine": "zzz",
                                     "winml_provider": "tpu", "timeout_s": "abc"})
        self.assertTrue(cfg["providers"][0]["enabled"])
        self.assertEqual(cfg["ui"]["locale"], "auto")
        self.assertEqual(cfg["ui"]["winml_provider"], "auto")
        self.assertEqual(cfg["interpret"]["vad"]["engine"], "auto")
        api = next(p for p in cfg["providers"] if p["name"] == "api")
        self.assertEqual(api["timeout_s"], 120.0)

    def test_save_config_file_roundtrip_strips_runtime_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = json.loads(json.dumps(DEFAULT_CONFIG))
            cfg["_config_path"] = "/should/not/be/written"
            target = Path(tmp) / "sub" / "config.json"
            settings_ui.save_config_file(cfg, target)
            raw = json.loads(target.read_text(encoding="utf-8"))
            self.assertNotIn("_config_path", raw)
            self.assertEqual(raw["ui"]["winml_provider"], "auto")
            self.assertFalse(list(target.parent.glob("*.tmp")))

    def test_load_settings_prefers_existing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.example.json").write_text(json.dumps({"ui": {"locale": "en-US"}}), encoding="utf-8")
            cfg, target = settings_ui.load_settings(root)
            self.assertEqual(cfg["ui"]["locale"], "en-US")
            self.assertEqual(target, (root / "config.json").resolve())
            (root / "config.json").write_text(json.dumps({"ui": {"locale": "ru-RU"}}), encoding="utf-8")
            cfg2, _ = settings_ui.load_settings(root)
            self.assertEqual(cfg2["ui"]["locale"], "ru-RU")

    def test_ai_url(self):
        self.assertEqual(settings_ui.ai_url("https://api.deepseek.com/v1"), "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(settings_ui.ai_url("https://api.deepseek.com/v1/"), "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(settings_ui.ai_url("https://x.com"), "https://x.com/v1/chat/completions")
        self.assertEqual(settings_ui.ai_url("http://127.0.0.1:8000/v1/chat/completions"), "http://127.0.0.1:8000/v1/chat/completions")

    def test_test_ai_endpoint_against_local_mock(self):
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                seen["auth"] = self.headers.get("Authorization")
                seen["path"] = self.path
                seen["model"] = body.get("model")
                if self.headers.get("Authorization") != "Bearer sk-ok":
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b'{"error":"bad key"}')
                    return
                data = json.dumps({"choices": [{"message": {"role": "assistant", "content": "pong"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}/v1"
            ok = settings_ui.test_ai_endpoint(base, "sk-ok", "demo-model", timeout=10)
            self.assertTrue(ok["ok"], ok)
            self.assertEqual(ok["status"], 200)
            self.assertIn("pong", ok["message"])
            self.assertEqual(seen, {"auth": "Bearer sk-ok", "path": "/v1/chat/completions", "model": "demo-model"})
            bad = settings_ui.test_ai_endpoint(base, "sk-bad", "demo-model", timeout=10)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["status"], 401)
            self.assertIn("API Key", bad["message"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()