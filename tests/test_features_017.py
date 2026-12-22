"""0.20.0：iOS 平台识别 + 移动端 Web/PWA（webui.py）+ iOS NPU（ANE/Core ML）+ iOS 打包脚本自检。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from amika_ng import __version__
from amika_ng import cli as cli_mod
from amika_ng import crossui
from amika_ng import npu as npu_mod
from amika_ng import platforms as pl
from amika_ng import storage
from amika_ng import webui

ROOT = Path(__file__).resolve().parents[1]
IS_WIN = os.name == "nt"


def _ios_platform(machine="arm64"):
    return pl.detect_platform(env={}, machine=machine, sys_platform="ios", os_release={})


def _http(url, *, data=None, headers=None, method=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


class IOSPlatformTests(unittest.TestCase):
    def test_detect_ios_arm64(self):
        p = _ios_platform("iPhone15,2")
        self.assertEqual(p["os"], "ios")
        self.assertEqual(p["arch"], "arm64")
        self.assertTrue(p["is_ios"])
        self.assertTrue(p["is_mobile"])
        self.assertFalse(p["termux"])
        self.assertEqual(p["package_format"], "ipa")
        self.assertEqual(pl.platform_tag(p), "ios-arm64")
        self.assertIn("iOS", p["os_label"])

    def test_detect_ios_via_darwin_plus_env(self):
        p = pl.detect_platform(env={"AMIKA_IOS": "1"}, machine="iPad13,4", sys_platform="darwin", os_release={})
        self.assertEqual(p["os"], "ios")
        self.assertEqual(p["arch"], "arm64")

    def test_detect_ios_simulator_x64(self):
        p = pl.detect_platform(env={"SIMULATOR_UDID": "abc"}, machine="x86_64", sys_platform="darwin", os_release={})
        self.assertEqual(p["os"], "ios")
        self.assertEqual(p["arch"], "x86_64")

    def test_mac_still_macos(self):
        p = pl.detect_platform(env={}, machine="arm64", sys_platform="darwin", os_release={})
        self.assertEqual(p["os"], "macos")

    def test_matrix_has_ios_column(self):
        ios = _ios_platform()
        rows = {r["key"]: r for r in pl.platform_matrix(ios)}
        self.assertEqual(rows["gui"]["ios"], "web")
        self.assertEqual(rows["core"]["ios"], "cli")
        self.assertEqual(rows["localapps"]["ios"], "none")
        self.assertEqual(rows["npu"]["ios"], "cli")
        self.assertTrue(pl.supports("gui", ios))
        self.assertTrue(pl.supports("npu", ios))
        self.assertFalse(pl.supports("desktop_pet", ios))
        mtext = pl.format_matrix(pl.platform_matrix(ios))
        self.assertIn("iOS", mtext)
        self.assertIn("PWA", mtext)

    def test_install_guide_ios(self):
        g = pl.install_guide(_ios_platform())
        for kw in ("iOS", "Safari", "添加到主屏幕", "amika-ng web", "a-Shell", "install-ios.sh", "Core ML", "build_ios.sh"):
            self.assertIn(kw, g, kw)
        self.assertIn("install-ios.sh", pl.install_guide(_ios_platform("x86_64")))

    def test_ipad_machine_name_is_arm64(self):
        self.assertEqual(pl.normalize_arch("iPad13,4")["arch"], "arm64")
        self.assertEqual(pl.normalize_arch("iPhone15,2")["arch"], "arm64")
        self.assertTrue(pl.normalize_arch("iPhone15,2")["is_arm"])


class IOSNpuTests(unittest.TestCase):
    def test_detect_apple_ane_on_ios(self):
        p = _ios_platform()
        items = npu_mod.detect_npus({}, p, cpu_brand="Apple A17 Pro", pnp_names=[], dev_nodes=[])
        self.assertEqual([i["vendor"] for i in items], ["apple"])
        a = items[0]
        self.assertEqual(a["platform"], "ios")
        self.assertTrue(a["mobile"])
        self.assertIn("coreml", a["runtimes"])
        self.assertNotIn("nnapi", a["runtimes"])
        self.assertNotIn("directml", a["runtimes"])
        self.assertEqual(a["runtimes"][-1], "purepy")

    def test_ios_npu_never_reports_nnapi_or_directml(self):
        items = npu_mod.detect_npus({}, _ios_platform(), cpu_brand="", pnp_names=[], dev_nodes=[])
        self.assertTrue(items)
        for it in items:
            self.assertNotIn("nnapi", it["runtimes"])
            self.assertNotIn("directml", it["runtimes"])
            self.assertIn("purepy", it["runtimes"])

    def test_plan_without_coreml_falls_back_to_purepy(self):
        items = npu_mod.detect_npus({}, _ios_platform(), cpu_brand="Apple A17 Pro", pnp_names=[], dev_nodes=[])
        plan = npu_mod.plan_npu_inference({}, items)
        self.assertEqual(plan["vendor"], "apple")
        self.assertEqual(plan["runtime"], "purepy")
        self.assertEqual(plan["mode"], "emulated")
        self.assertFalse(plan["native_ready"])
        self.assertIn("purepy", plan["chain"])

    def test_plan_with_coreml_available_uses_coreml_ep(self):
        def fake_rt(rt):
            if rt == "coreml":
                return {"runtime": "coreml", "available": True, "kind": "native", "detail": "fake"}
            return {"runtime": rt, "available": rt == "purepy", "kind": "missing", "detail": ""}
        with mock.patch.object(npu_mod, "runtime_status", side_effect=fake_rt):
            items = npu_mod.detect_npus({}, _ios_platform(), cpu_brand="Apple A17 Pro", pnp_names=[], dev_nodes=[])
            apple = items[0]
            self.assertTrue(apple["native_ready"])
            self.assertEqual(apple["effective_runtime"], "coreml")
            plan = npu_mod.plan_npu_inference({}, items)
        self.assertEqual(plan["runtime"], "coreml")
        self.assertEqual(plan["mode"], "native")
        self.assertTrue(plan["native_ready"])
        self.assertEqual(plan["onnxruntime_provider"], "CoreMLExecutionProvider")
        self.assertEqual(plan["provider_options"].get("MLComputeUnits"), "ALL")
        self.assertEqual(plan["provider_options"].get("ModelFormat"), "NeuralNetwork")

    def test_coreml_runtime_status_shape(self):
        st = npu_mod.runtime_status("coreml")
        self.assertEqual(st["runtime"], "coreml")
        self.assertIn("available", st)
        self.assertIn("detail", st)

    def test_apple_vendor_platforms_include_ios(self):
        apple = npu_mod.VENDOR_BY_ID["apple"]
        self.assertIn("ios", apple["platforms"])
        self.assertIn("macos", apple["platforms"])


class IOSStorageTests(unittest.TestCase):
    def test_ios_mounts_include_home_and_documents(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "Documents").mkdir()
            (Path(td) / "Library").mkdir()
            env = {"AMIKA_IOS": "1", "HOME": td, "USERPROFILE": td}
            with mock.patch.dict(os.environ, env, clear=False):
                roots = storage._posix_mounts()
            norm = [os.path.normpath(r) for r in roots]
            self.assertIn(os.path.normpath(td), norm)
            self.assertIn(os.path.normpath(os.path.join(td, "Documents")), norm)


class MobileCommandTests(unittest.TestCase):
    def test_assistant_mobile_command(self):
        from amika_ng.pet_assistant import PetAssistant
        a = PetAssistant({}, companion=crossui._Companion(), auto_speak=False)
        res = a.handle("/手机")
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "mobile")
        for kw in ("amika-ng web --lan", "添加到主屏幕", "a-Shell", "install-ios.sh"):
            self.assertIn(kw, res["text"], kw)

    def test_offline_reply_mentions_mobile(self):
        self.assertIn("/手机", crossui._offline_reply("你好", {}))

    def test_cli_web_parser(self):
        args = cli_mod.build_parser().parse_args(["web", "--lan", "--port", "9001", "--token", "pw", "--open"])
        self.assertIs(args.func, cli_mod.cmd_web)
        self.assertTrue(args.lan)
        self.assertEqual(args.port, 9001)
        self.assertEqual(args.token, "pw")
        self.assertTrue(args.open)
        defaults = cli_mod.build_parser().parse_args(["web"])
        self.assertEqual(defaults.host, "127.0.0.1")
        self.assertEqual(defaults.port, 8765)

    def test_cli_platform_guide_mentions_ios(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli_mod.main(["platform", "guide"])
        self.assertEqual(code, 0, err.getvalue())
        text = out.getvalue()
        self.assertIn("install-ios.sh", text)
        self.assertIn("build_ios.sh", text)

    def test_version_is_017(self):
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                code = cli_mod.main(["--version"])
            except SystemExit as exc:
                code = int(exc.code or 0)
        self.assertEqual(code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_banner_contains_lan_url_and_ipad_tip(self):
        b = webui.format_banner("0.0.0.0", 8765, "abc123", lan=True)
        self.assertIn("http://127.0.0.1:8765/?token=abc123", b)
        self.assertIn("添加到主屏幕", b)
        self.assertIn("iPhone", b)


class WebUITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {"attachments": {"store_dir": str(Path(self.tmp.name) / "attachments")}}
        self.srv = webui.create_server(self.cfg, "127.0.0.1", 0, token="")
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            self.thread.join(timeout=2)
            self.tmp.cleanup()

    def _json_post(self, path, obj, headers=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        code, body, _ = _http(self.base + path, data=data, headers=h, method="POST")
        return code, json.loads(body.decode("utf-8"))

    def test_index_is_mobile_pwa(self):
        code, body, headers = _http(self.base + "/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        for kw in ("apple-mobile-web-app-capable", "apple-touch-icon", "manifest.webmanifest",
                   "viewport-fit=cover", "Amika", "添加到主屏幕", "/api/chat", "/api/upload", "serviceWorker"):
            self.assertIn(kw, html, kw)
        self.assertIn("text/html", headers.get("Content-Type", ""))

    def test_manifest_and_sw(self):
        code, body, headers = _http(self.base + "/manifest.webmanifest")
        self.assertEqual(code, 200)
        m = json.loads(body.decode("utf-8"))
        self.assertEqual(m["name"], "AmikaNG · 艾米卡")
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["start_url"], "/")
        self.assertTrue(any(i["src"] == "/icon.png" and i["sizes"] == "192x192" for i in m["icons"]))
        self.assertIn("manifest", headers.get("Content-Type", ""))
        code, sw, h2 = _http(self.base + "/sw.js")
        self.assertEqual(code, 200)
        from amika_ng import __version__
        self.assertIn(f"amika-ng-shell-{__version__}", sw.decode("utf-8"))
        self.assertIn("javascript", h2.get("Content-Type", ""))

    def test_icons_are_valid_png(self):
        for path, size in (("/icon.png", 192), ("/apple-touch-icon.png", 180)):
            code, body, headers = _http(self.base + path)
            self.assertEqual(code, 200)
            self.assertEqual(headers.get("Content-Type"), "image/png")
            self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")
            # IHDR width/height
            w = int.from_bytes(body[16:20], "big")
            h = int.from_bytes(body[20:24], "big")
            self.assertEqual((w, h), (size, size))

    def test_healthz_and_status(self):
        code, body, _ = _http(self.base + "/healthz")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])
        code, body, _ = _http(self.base + "/api/status")
        self.assertEqual(code, 200)
        st = json.loads(body.decode("utf-8"))
        from amika_ng import __version__
        self.assertEqual(st["version"], __version__)
        self.assertIn("platform", st)
        self.assertIn("os", st["platform"])
        self.assertTrue(st["web"]["mobile_pwa"])
        self.assertTrue(st["web"]["upload"])
        self.assertIn("npu_plan", st)

    def test_chat_platform_command(self):
        code, j = self._json_post("/api/chat", {"text": "/平台"})
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertIn("跨平台信息", j["text"])
        self.assertIn("产物标签", j["text"])

    def test_chat_mobile_command(self):
        code, j = self._json_post("/api/chat", {"text": "/手机"})
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertEqual(j["kind"], "mobile")
        self.assertIn("添加到主屏幕", j["text"])

    def test_chat_empty_text_rejected(self):
        code, j = self._json_post("/api/chat", {"text": "   "})
        self.assertEqual(code, 400)
        self.assertFalse(j["ok"])

    def test_upload_raw_bytes_enters_attachment_library(self):
        url = self.base + "/api/upload?name=" + urllib.parse.quote("hello-amika.txt")
        code, body, _ = _http(url, data="你好 Amika，来自 iPhone 的上传测试。".encode("utf-8"),
                              headers={"Content-Type": "application/octet-stream"}, method="POST")
        self.assertEqual(code, 200)
        j = json.loads(body.decode("utf-8"))
        self.assertTrue(j.get("ok"), j)
        self.assertTrue(j.get("id", "").startswith("att_"))
        code, body, _ = _http(self.base + "/api/attachments")
        items = json.loads(body.decode("utf-8"))["items"]
        self.assertTrue(any(it.get("id") == j["id"] for it in items))

    def test_upload_multipart_photo(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        boundary = "----AmikaTestBoundary123"
        body = (f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="photo.png"\r\n'
                f"Content-Type: image/png\r\n\r\n").encode("utf-8") + png + f"\r\n--{boundary}--\r\n".encode("utf-8")
        code, resp, _ = _http(self.base + "/api/upload", data=body,
                              headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
        self.assertEqual(code, 200)
        j = json.loads(resp.decode("utf-8"))
        self.assertTrue(j.get("ok"), j)
        self.assertEqual(j.get("title"), "photo.png")
        self.assertEqual(j.get("kind"), "image")
        self.assertEqual(j.get("name"), "photo.png")

    def test_safe_name_blocks_traversal(self):
        self.assertEqual(webui._safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(webui._safe_name("..\\..\\win.ini"), "win.ini")
        self.assertNotIn("/", webui._safe_name("a/b/c.txt"))

    def test_unknown_path_404(self):
        code, body, _ = _http(self.base + "/no-such")
        self.assertEqual(code, 404)


class WebUITokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = {"attachments": {"store_dir": str(Path(self.tmp.name) / "att")}}
        self.srv = webui.create_server(cfg, "127.0.0.1", 0, token="s3cret")
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            self.thread.join(timeout=2)
            self.tmp.cleanup()

    def test_api_requires_token(self):
        code, _, _ = _http(self.base + "/api/status")
        self.assertEqual(code, 401)
        code, body, _ = _http(self.base + "/api/status?token=s3cret")
        self.assertEqual(code, 200)
        from amika_ng import __version__
        self.assertEqual(json.loads(body)["version"], __version__)
        code, _, _ = _http(self.base + "/api/status?token=wrong")
        self.assertEqual(code, 401)

    def test_token_header_and_bearer(self):
        code, _, _ = _http(self.base + "/api/status", headers={"X-Amika-Token": "s3cret"})
        self.assertEqual(code, 200)
        code, _, _ = _http(self.base + "/api/status", headers={"Authorization": "Bearer s3cret"})
        self.assertEqual(code, 200)

    def test_token_does_not_leak_into_html(self):
        code, body, _ = _http(self.base + "/?token=s3cret")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertNotIn("s3cret", html)
        self.assertIn("localStorage", html)


class IOSPackagingTests(unittest.TestCase):
    def test_ios_packaging_files_present(self):
        for rel in ("packaging/ios/install-ios.sh", "packaging/ios/build_ios.sh",
                    "packaging/ios/README.md", "packaging/ios/briefcase.toml.example"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        readme = (ROOT / "packaging/ios/README.md").read_text(encoding="utf-8")
        for kw in ("Web/PWA", "a-Shell", "Xcode", "Apple Developer", "Core ML", "install-ios.sh", "build_ios.sh"):
            self.assertIn(kw, readme)

    def test_project_metadata_017(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        from amika_ng import __version__
        self.assertIn(f'version = "{__version__}"', pyproject)
        self.assertIn('amika-ng = "amika_ng.cli:main"', pyproject)

    @unittest.skipIf(IS_WIN, "shell 脚本语法与可执行位在 Linux/macOS 上验证")
    def test_ios_scripts_syntax_and_executable(self):
        bash = shutil.which("bash")
        for rel in ("packaging/ios/install-ios.sh", "packaging/ios/build_ios.sh"):
            p = ROOT / rel
            self.assertTrue(os.access(p, os.X_OK), f"{rel} should be executable")
            if bash:
                res = subprocess.run([bash, "-n", str(p)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{rel}: {res.stderr}")

    @unittest.skipIf(IS_WIN, "a-Shell 模拟安装流程在 Linux 上验证")
    def test_install_ios_script_simulated_ash(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("no bash")
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td) / "home"
            fake_home.mkdir()
            env = dict(os.environ, HOME=str(fake_home), AMIKA_IOS="1")
            res = subprocess.run([bash, str(ROOT / "packaging/ios/install-ios.sh"), "--force"],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            launcher = fake_home / "bin" / "amika-ng"
            self.assertTrue(launcher.is_file(), res.stdout)
            ver = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)
            from amika_ng import __version__
            self.assertIn(__version__, ver.stdout)
            plat = subprocess.run([str(launcher), "platform", "--json"], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(plat.returncode, 0, plat.stderr)
            self.assertEqual(json.loads(plat.stdout)["os"], "ios")
            un = subprocess.run([bash, str(ROOT / "packaging/ios/install-ios.sh"), "--uninstall", "--force"],
                                capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(un.returncode, 0, un.stdout + un.stderr)
            self.assertFalse(launcher.exists())


if __name__ == "__main__":
    unittest.main()