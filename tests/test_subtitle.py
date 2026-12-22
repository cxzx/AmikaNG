"""字幕窗渲染测试（不进入 mainloop；无图形环境时自动跳过）。"""
import unittest

from amika_ng.i18n import I18n


class SubtitleWindowTests(unittest.TestCase):
    def _make(self, **kwargs):
        from amika_ng.interpret.subtitle import SubtitleWindow
        kw = {"duration_ms": 0}
        kw.update(kwargs)
        try:
            win = SubtitleWindow(i18n=I18n("zh-CN"), **kw)
        except Exception as exc:
            self.skipTest(f"tkinter unavailable: {exc}")
        win.root.withdraw()
        return win

    def test_render_segment_and_close(self):
        win = self._make()
        try:
            win.push({"type": "segment", "speaker": "麦克风", "source_text": "hello world",
                      "translated_text": "你好世界", "uncertain": True})
            win._poll()
            self.assertEqual(win.source_var.get(), "hello world")
            self.assertEqual(win.translation_var.get(), "⚠ 你好世界")
            self.assertIn("麦克风", win.status_var.get())
            win.push({"type": "done", "segments": 3})
            win._poll()
            self.assertIn("3", win.status_var.get())
            win.push({"type": "language"})
            win._poll()
            self.assertEqual(win.hint_var.get(), I18n("zh-CN").t("subtitle.hint"))
            win.push({"type": "close"})
            win._poll()
            self.assertTrue(win.closed)
        finally:
            win.close()

    def test_auto_hide_clears_lines(self):
        win = self._make()
        try:
            win.push({"type": "segment", "source_text": "abc", "translated_text": "甲乙"})
            win._poll()
            win._auto_hide()
            self.assertEqual(win.source_var.get(), "")
            self.assertEqual(win.translation_var.get(), "")
            win.push({"type": "close"})
            win._poll()
        finally:
            win.close()

    def test_processing_and_error_status(self):
        win = self._make()
        try:
            win.push({"type": "processing"})
            win._poll()
            self.assertEqual(win.status_var.get(), I18n("zh-CN").t("subtitle.processing"))
            win.push({"type": "error", "message": "boom"})
            win._poll()
            self.assertEqual(win.status_var.get(), "boom")
            win.push({"type": "close"})
            win._poll()
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()