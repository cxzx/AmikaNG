"""0.43.0：AmikaNG 龙女 AI 助手自研桌面界面 + 龙女按需侧载 + 设置并入。

覆盖：
  * 自研界面 HTML（AmikaNG 龙女 AI 助手品牌、左侧导航、聊天主区、设置页、龙女侧栏懒加载）
  * 应用窗口命令构造（--app= 独立窗口，不引入第三方壳）
  * /api/settings GET/POST 持久化与密钥脱敏
  * /api/chat 透传 mode=agent
  * 品牌资源路由
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from amika_ng import desktop_ui, webui
from amika_ng.settings_ui import load_settings


def _http(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.read(), dict(r.headers)


class DesktopShellHtmlTests(unittest.TestCase):
    def test_template_is_amika_dragon_girl_not_third_party_app(self):
        html = desktop_ui.render_html("9.9.9")
        for kw in ("AmikaNG", "龙女 AI 助手", "东方青龙", "龙女侧载", "设置已并入", "/api/settings",
                   "/api/chat", "/api/upload", "/api/avatar", "/api/smarthome/devices",
                   "apple-mobile-web-app-capable", "添加到主屏幕", "serviceWorker", "口型",
                   'id="sidecar"', 'id="dh-canvas"', "translateX(105%)", "ensureLoaded()", "dragon-stage", "panel-open", "btn-collapse-panel", "openPanel(", "你好，有什么可以帮你？", "#composer{order:1", "border-radius:26px", "background:#f7f7f8"):
            self.assertIn(kw, html, kw)
        self.assertIn("9.9.9", html)
        self.assertNotIn("Copilot 桌面应用", html)
        # clean-room：不引用第三方脚本/样式/iframe/远程品牌资源
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<iframe", html)
        self.assertNotIn("copilot.microsoft.com", html)
        self.assertNotIn("cdn.", html)
        self.assertIn("AmikaNG", html)
        self.assertIn("点击龙女形象即可侧载", html)
        self.assertIn("body.panel-open .app{transform:none", html)
        self.assertNotIn("自研 Copilot", html)

    def test_sidecar_is_hidden_by_default_and_lazy(self):
        html = desktop_ui.render_html("1.0.0")
        self.assertIn("#sidecar{", html)
        self.assertIn("visibility:hidden", html)
        self.assertIn("this.ensureLoaded()", html)
        # 默认启动不应主动 open 龙女
        self.assertNotIn("DragonGirl.open('manual')", html)

    def test_window_command_is_self_contained_app_window(self):
        cmd = desktop_ui.build_window_command("http://127.0.0.1:9999/?token=x", width=1200, height=800,
                                               profile_dir="/tmp/profile", browser="/fake/chrome")
        self.assertIsInstance(cmd, list)
        self.assertEqual(cmd[0], "/fake/chrome")
        self.assertIn("--app=http://127.0.0.1:9999/?token=x", cmd)
        self.assertIn("--window-size=1200,800", cmd)
        self.assertTrue(any(x.startswith("--user-data-dir=") for x in cmd))


class DesktopSettingsApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmp.name) / "config.json"
        self.cfg = {"attachments": {"store_dir": str(Path(self.tmp.name) / "attachments")}}
        self.srv = webui.create_server(self.cfg, "127.0.0.1", 0, token="", config_path=str(self.cfg_path))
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

    def _json_post(self, path: str, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        code, body, _ = _http(self.base + path, data=data,
                              headers={"Content-Type": "application/json"}, method="POST")
        return code, json.loads(body.decode("utf-8"))

    def test_index_serves_new_shell(self):
        code, body, headers = _http(self.base + "/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("龙女 AI 助手", html)
        self.assertIn("text/html", headers.get("Content-Type", ""))

    def test_branding_assets(self):
        for path in ("/branding/logo.png", "/branding/logo_square.png"):
            code, body, headers = _http(self.base + path)
            self.assertEqual(code, 200)
            self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")
            self.assertTrue(headers.get("Content-Type", "").startswith("image/png"))

    def test_settings_get_defaults_and_masks_key(self):
        code, body, _ = _http(self.base + "/api/settings")
        self.assertEqual(code, 200)
        j = json.loads(body.decode("utf-8"))
        self.assertTrue(j["ok"])
        self.assertEqual(j["mode"], "local")
        self.assertEqual(j["dragon_girl"]["mode"], "auto")
        self.assertTrue(j["dragon_girl"]["auto_hide"])
        self.assertFalse(j["api_key_set"])
        self.assertEqual(j["api_key"], "")
        self.assertTrue(any(m["id"] == "auto" for m in j["copilot_models"]))
        self.assertTrue(j["config_path"].endswith("config.json"))

    def test_settings_post_persists_and_applies(self):
        payload = {
            "mode": "api",
            "base_url": "https://example.com/v1",
            "api_model": "test-model",
            "api_key": "sk-secret-123",
            "timeout_s": 45,
            "tts_enabled": True,
            "tts_rate": 2,
            "language": "zh-CN",
            "dragon_girl": {"mode": "always", "auto_hide": False, "open_on_voice": True, "scale": 1.2},
        }
        code, j = self._json_post("/api/settings", payload)
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertTrue(j["persisted"])
        self.assertEqual(j["mode"], "api")
        self.assertEqual(j["base_url"], "https://example.com/v1")
        self.assertEqual(j["api_model"], "test-model")
        self.assertTrue(j["api_key_set"])
        self.assertEqual(j["api_key"], "", "GET 响应不得泄露明文 Key")
        self.assertEqual(j["dragon_girl"], {"mode": "always", "auto_hide": False, "open_on_voice": True, "scale": 1.2})
        self.assertTrue(j["tts_enabled"])
        self.assertEqual(j["tts_rate"], 2)

        cfg, path = load_settings(config_path=self.cfg_path)
        self.assertEqual(str(path), str(self.cfg_path))
        providers = {p.get("name"): p for p in cfg.get("providers") or []}
        self.assertTrue(providers["api"]["enabled"])
        self.assertEqual(providers["api"]["base_url"], "https://example.com/v1")
        self.assertEqual(providers["api"]["api_key"], "sk-secret-123")
        self.assertEqual(cfg["ui"]["dragon_girl"]["mode"], "always")
        self.assertEqual(cfg["ui"]["dragon_girl"]["scale"], 1.2)
        self.assertTrue(cfg["interpret"]["tts"]["enabled"])

        # 再次 GET 应看到已持久化状态，且仍不泄露 Key
        code, body, _ = _http(self.base + "/api/settings")
        j2 = json.loads(body.decode("utf-8"))
        self.assertEqual(j2["mode"], "api")
        self.assertTrue(j2["api_key_set"])
        self.assertNotIn("sk-secret-123", body.decode("utf-8"))

        # 留空 api_key 不应清空已有 Key
        code, j3 = self._json_post("/api/settings", {"mode": "api", "api_key": ""})
        self.assertEqual(code, 200)
        self.assertTrue(j3["api_key_set"])
        cfg2, _ = load_settings(config_path=self.cfg_path)
        p2 = {p.get("name"): p for p in cfg2.get("providers") or []}
        self.assertEqual(p2["api"]["api_key"], "sk-secret-123")

        # 切回本地模式
        code, j4 = self._json_post("/api/settings", {"mode": "local", "dragon_girl": {"mode": "off"}})
        self.assertEqual(code, 200)
        self.assertEqual(j4["mode"], "local")
        self.assertEqual(j4["dragon_girl"]["mode"], "off")
        cfg3, _ = load_settings(config_path=self.cfg_path)
        p3 = {p.get("name"): p for p in cfg3.get("providers") or []}
        self.assertTrue(p3["local"]["enabled"])
        self.assertFalse(p3["api"]["enabled"])

    def test_chat_mode_agent_passthrough(self):
        # /平台 在 agent 模式下也会被工具 Agent 处理并返回文本；只验证接口接受 mode 字段
        code, j = self._json_post("/api/chat", {"text": "/平台", "mode": "chat"})
        self.assertEqual(code, 200)
        self.assertTrue(j.get("ok"))
        self.assertIn("跨平台信息", j.get("text") or "")


if __name__ == "__main__":
    unittest.main()