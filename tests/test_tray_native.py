"""自研原生托盘测试：图标像素算法、菜单描述、Win32 注册/刷新/停止，以及“零 pystray/Pillow 依赖”守卫。"""
import re
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.i18n import I18n
from amika_ng import tray as tray_mod
from amika_ng.tray import ID_LANG_BASE, ID_LANGUAGE, ID_OPEN, ID_QUIT, ID_SETTINGS, ID_TOGGLE, TrayApp, icon_pixels


class TrayPureTests(unittest.TestCase):
    def test_source_has_no_third_party_tray_or_image_dependency(self):
        pattern = re.compile(r"^\s*(import|from)\s+(pystray|PIL)\b", re.M)
        for path in (ROOT / "amika_ng").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(pattern.search(text), f"{path} 仍引用 pystray/PIL")

    def test_bootstrap_does_not_require_pystray_or_pillow(self):
        from amika_ng import bootstrap
        ids = {row[0]: row for row in bootstrap.PIP_MODULES}
        self.assertNotIn("pystray", ids)
        self.assertNotIn("pillow", ids)
        # 0.6.0：sounddevice / soundcard 不再走 pip，改为收编进程序私有运行时 runtime/pydeps 随 EXE 内置
        self.assertNotIn("sounddevice", ids)
        self.assertNotIn("soundcard", ids)
        self.assertNotIn("llama-cpp-python", " ".join(ids))
        joined = " ".join(bootstrap.PRIVATE_PIP_SPECS_WIN)
        self.assertIn("sounddevice", joined)
        self.assertIn("soundcard", joined)
        self.assertIn("onnxruntime-directml", joined)

    def test_icon_pixels_shape_alpha_and_colors(self):
        pix = icon_pixels(32)
        self.assertEqual(len(pix), 32 * 32 * 4)
        self.assertEqual(len(icon_pixels(16)), 16 * 16 * 4)
        alpha = lambda x, y: pix[(y * 32 + x) * 4 + 3]
        self.assertEqual(alpha(0, 0), 0)                 # 左上角透明（圆形之外）
        self.assertEqual(alpha(16, 3), 255)              # 圆内顶部不透明
        # 中心像素为蓝色底（预乘 BGRA：b 最大、r 次之）
        i = (16 * 32 + 16) * 4
        b, g, r, a = pix[i], pix[i + 1], pix[i + 2], pix[i + 3]
        self.assertEqual(a, 255)
        self.assertGreater(b, g)      # 蓝色分量最大
        self.assertGreater(g, r)
        # 存在白色像素（眼睛 / 微笑）
        whites = sum(1 for k in range(0, len(pix), 4)
                     if pix[k] == 255 and pix[k + 1] == 255 and pix[k + 2] == 255 and pix[k + 3] == 255)
        self.assertGreater(whites, 10)

    def test_menu_spec_reflects_state_and_language(self):
        app = TrayApp(i18n=I18n("zh-CN"))
        items = app.menu_spec()
        self.assertEqual([m["id"] for m in items], [ID_OPEN, ID_TOGGLE, ID_SETTINGS, 1006, ID_LANGUAGE, ID_QUIT])
        self.assertEqual(items[1]["label"], I18n("zh-CN").t("tray.start_interpret"))
        app.running = True
        self.assertEqual(app.menu_spec()[1]["label"], I18n("zh-CN").t("tray.stop_interpret"))
        lang = [m for m in app.menu_spec() if m["id"] == ID_LANGUAGE][0]["children"]
        self.assertEqual(len(lang), 3)
        self.assertEqual([c["id"] for c in lang], [ID_LANG_BASE, ID_LANG_BASE + 1, ID_LANG_BASE + 2])
        self.assertTrue(next(c for c in lang if c["code"] == app.i18n.locale)["checked"])
        self.assertEqual(sum(1 for c in lang if c["checked"]), 1)

    def test_command_dispatch_calls_callbacks(self):
        calls = []
        app = TrayApp(i18n=I18n("zh-CN"), on_open=lambda: calls.append("open"),
                      on_start=lambda: calls.append("start"), on_stop=lambda: calls.append("stop"),
                      on_settings=lambda: calls.append("settings"), on_language=lambda c: calls.append("lang:" + c),
                      on_quit=lambda: calls.append("quit"))
        app._handle_command(ID_OPEN)
        app._handle_command(ID_TOGGLE)
        self.assertTrue(app.running)
        app._handle_command(ID_TOGGLE)
        self.assertFalse(app.running)
        app._handle_command(ID_SETTINGS)
        app._handle_command(ID_LANG_BASE + 1)
        app._handle_command(ID_QUIT)
        self.assertEqual(calls[:4], ["open", "start", "stop", "settings"])
        self.assertTrue(calls[4].startswith("lang:"))
        self.assertEqual(calls[5], "quit")


@unittest.skipUnless(sys.platform == "win32", "原生 Win32 托盘仅 Windows")
class NativeTrayIntegrationTests(unittest.TestCase):
    def test_register_icon_refresh_and_stop(self):
        app = TrayApp(i18n=I18n("zh-CN"))
        th = threading.Thread(target=app.run, name="tray-test", daemon=True)
        th.start()
        try:
            self.assertTrue(app.wait_ready(8), "托盘在 8 秒内未就绪")
            self.assertFalse(app._add_failed)
            self.assertTrue(app._hwnd)
            self.assertTrue(app._hicon)
            app.running = True
            app.refresh()          # 运行中更新提示，不应抛异常
            time.sleep(0.15)
        finally:
            app.stop()
            th.join(5)
        self.assertFalse(th.is_alive(), "stop() 后消息循环应退出")
        self.assertIsNone(app._icon)


if __name__ == "__main__":
    unittest.main()