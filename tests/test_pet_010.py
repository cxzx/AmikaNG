"""0.10.0 龙女主程序：桌宠主界面 + 单进程 AI 助手接入自检。"""
import sys
import threading
import time
import unittest
from types import SimpleNamespace

from amika_ng import __version__
from amika_ng.config import DEFAULT_CONFIG
from amika_ng.live2d import ACTIONS, ACTION_LABELS, Live2DCompanion
from amika_ng.pet_assistant import PetAssistant, detect_action_command
from amika_ng.pet_app import MUTEX_NAME, PetApp, SingleInstance


class _FakeCompanion:
    def __init__(self):
        self.calls = []
        self.state = SimpleNamespace(set_expression=lambda e: self.calls.append(("expr", e)))

    def set_state(self, s):
        self.calls.append(("state", s))

    def do_action(self, a, d=None):
        self.calls.append(("action", a))
        return True

    def say(self, t, duration=5.0):
        self.calls.append(("say", t))

    def set_level(self, v):
        pass


class _FakeRouter:
    def __init__(self):
        self.seen = []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return SimpleNamespace(content="你好呀，我是艾米卡～", model="fake-model")


class _FakeSuperbody:
    """测试注入：0.28 起助手聊天默认只走超模型/超体，不再回退本地路由。"""

    def __init__(self, text="你好呀，我是艾米卡～", ok=True, error=None):
        self.text = text
        self.ok = ok
        self.error = error

    def chat(self, *a, **k):
        if not self.ok:
            return {"ok": False, "error": self.error or "boom", "text": ""}
        return {"ok": True, "text": self.text, "model": "fake-model", "source": "amika_super",
                "raw": {"source": "amika_super"}, "multimodal": False, "modalities": [],
                "memory_hits": [], "perception": None}

    def status(self):
        return {"enabled": True, "capabilities": []}

    def close(self):
        pass


class _FakeMemory:
    def __init__(self):
        self.items = []

    def add_memory(self, content, **kw):
        self.items.append({"content": content, **kw})
        return len(self.items)

    def search(self, query, k=8, **kw):
        return [{"content": it["content"]} for it in self.items][:k]

    def close(self):
        pass


class DragonGirlPetTests(unittest.TestCase):
    def test_version_bumped(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split(".")[:2]), (0, 10))

    def test_new_actions_present(self):
        for a in ("sit", "sleep", "eat"):
            self.assertIn(a, ACTIONS)
            self.assertIn(a, ACTION_LABELS)

    def test_config_defaults(self):
        l2 = DEFAULT_CONFIG["live2d"]
        self.assertEqual(l2["renderer"], "auto")
        self.assertEqual(l2["width"], 330)
        self.assertEqual(l2["height"], 460)
        self.assertTrue(l2["roam"])
        self.assertTrue(l2["auto_actions"])
        self.assertTrue(DEFAULT_CONFIG["pet"]["auto_speak"])

    def test_detect_action_command(self):
        cases = {"跳个舞": "dance", "坐下": "sit", "打个盹": "sleep", "吃点东西": "eat",
                 "挥挥手": "wave", "转个圈": "spin", "伸个懒腰": "stretch", "摇尾巴": "tail_wag"}
        for text, act in cases.items():
            self.assertEqual(detect_action_command(text), act, text)
        self.assertIsNone(detect_action_command("今天天气怎么样"))
        self.assertIsNone(detect_action_command(""))

    def test_assistant_chat(self):
        comp = _FakeCompanion()
        router = _FakeRouter()
        mem = _FakeMemory()
        a = PetAssistant({"live2d": {"max_history": 6}}, companion=comp, router=router, memory=mem,
                         superbody=_FakeSuperbody(), auto_speak=False)
        res = a.handle("你好")
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "chat")
        self.assertIn("艾米卡", res["text"])
        self.assertEqual(res["model"], "fake-model")
        self.assertEqual(len(a._history), 2)
        self.assertTrue(any(c[0] == "say" for c in comp.calls))
        self.assertTrue(any(c[0] == "state" and c[1] == "idle" for c in comp.calls))
        a.close()

    def test_assistant_action_remember_recall(self):
        comp = _FakeCompanion()
        mem = _FakeMemory()
        a = PetAssistant({}, companion=comp, router=_FakeRouter(), memory=mem, auto_speak=False)
        r1 = a.handle("跳个舞")
        self.assertEqual((r1["kind"], r1["action"]), ("action", "dance"))
        self.assertIn(("action", "dance"), comp.calls)
        r2 = a.handle("记住：我喜欢喝俄式红茶")
        self.assertEqual(r2["kind"], "remember")
        self.assertEqual(mem.items[0]["content"], "我喜欢喝俄式红茶")
        r3 = a.handle("你记得我喜欢什么吗")
        self.assertEqual(r3["kind"], "recall")
        self.assertIn("俄式红茶", r3["text"])
        self.assertEqual(a.handle("")["ok"], False)
        a.close()

    def test_assistant_error_is_caught(self):
        class _BadRouter:
            def chat(self, *a, **k):
                raise RuntimeError("boom")
        a = PetAssistant({}, companion=_FakeCompanion(), router=_FakeRouter(), memory=_FakeMemory(),
                         superbody=_FakeSuperbody(ok=False, error="boom"), auto_speak=False)
        res = a.handle("你好")
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "error")
        self.assertIn("boom", res["text"])
        a.close()

    def test_assistant_agent_empty_task(self):
        a = PetAssistant({}, companion=_FakeCompanion(), router=_FakeRouter(), memory=_FakeMemory(), auto_speak=False)
        res = a.handle("/agent")
        self.assertEqual(res["kind"], "agent")
        self.assertFalse(res["ok"])
        a.close()

    def test_status_fields(self):
        comp = _FakeCompanion()
        a = PetAssistant({"pet": {"auto_speak": False}}, companion=comp, router=_FakeRouter(), memory=_FakeMemory())
        st = a.status()
        self.assertEqual(st["router_loaded"], True)
        self.assertEqual(st["auto_speak"], False)
        self.assertIn("eat", st["actions"])
        a.close()

    @unittest.skipUnless(sys.platform == "win32", "单实例互斥体仅 Windows")
    def test_single_instance_mutex(self):
        name = "Local\\AmikaNG.Test." + str(time.time_ns())
        first = SingleInstance(name)
        self.assertTrue(first.acquire())
        second = SingleInstance(name)
        try:
            self.assertFalse(second.acquire())
            self.assertTrue(second.already_running)
        finally:
            first.release()
        third = SingleInstance(name)
        try:
            self.assertTrue(third.acquire())
        finally:
            third.release()
        self.assertTrue(MUTEX_NAME.startswith("Local\\AmikaNG"))

    def test_tray_menu_includes_chat_when_callback_set(self):
        from amika_ng.i18n import I18n
        from amika_ng.tray import ID_CHAT, ID_LOOK, ID_VOICE, TrayApp
        app = TrayApp(i18n=I18n("zh-CN"), on_chat=lambda: None, on_voice=lambda: None, on_look=lambda: None)
        ids = [m["id"] for m in app.menu_spec()]
        for i in (ID_CHAT, ID_VOICE, ID_LOOK):
            self.assertIn(i, ids)
        plain = TrayApp(i18n=I18n("zh-CN"))
        self.assertNotIn(ID_CHAT, [m["id"] for m in plain.menu_spec()])

    def test_pet_app_rejects_second_instance(self):
        name = "Local\\AmikaNG.Test." + str(time.time_ns())
        first = SingleInstance(name)
        self.assertTrue(first.acquire())
        try:
            app2 = PetApp(DEFAULT_CONFIG, instance=SingleInstance(name))
            if sys.platform.startswith("win"):
                self.assertEqual(app2.run(), 0)
                self.assertEqual(app2.companion, None)  # 未启动第二个桌宠
        finally:
            first.release()

    def test_pet_app_chat_worker_uses_assistant(self):
        app = PetApp({}, serve_gateway=False, start_tray=False, auto_speak=False)
        app.assistant = PetAssistant({}, companion=_FakeCompanion(), router=_FakeRouter(), memory=_FakeMemory(),
                                     auto_speak=False)
        lines = []
        app._chat_append = lines.append
        app._chat_busy = lambda b: None
        app._answer_worker("你好", "chat")
        self.assertTrue(any("艾米卡" in l for l in lines))
        self.assertFalse(app._busy.is_set())

    def test_companion_status_contract(self):
        comp = Live2DCompanion({"live2d": {"roam": False}})
        st = comp.status()
        for k in ("style", "renderer_kind", "renderer_error", "roam_enabled", "running", "hwnd", "error", "width", "height"):
            self.assertIn(k, st)
        self.assertEqual(st["width"], 330)
        self.assertEqual(st["height"], 460)
        self.assertFalse(st["roam_enabled"])
        self.assertIsNone(st["error"])

    def test_gl_renderer_optional(self):
        try:
            from amika_ng.live2d_gl import GL3DRenderer
            r = GL3DRenderer(detail="medium", supersample=1)
        except Exception as exc:
            self.skipTest(f"OpenGL 不可用: {exc}")
        try:
            st = r.status()
            self.assertEqual(st["engine"], "opengl-gpu")
            self.assertGreater(st["vertices"], 1000)
            self.assertGreater(st["triangles"], 1000)
            rgba = r.render_rgba(120, 160, {"phase": 0.5, "state": "idle", "mouth": 0.0, "blink": 0.0,
                                            "expression": "neutral", "action": "idle", "action_t": 0.0,
                                            "action_duration": 1.0, "action_progress": 0.0})
            self.assertEqual(tuple(rgba.shape[:2]), (160, 120))
            self.assertEqual(rgba.shape[2], 4)
            self.assertGreater(int((rgba[:, :, 3] > 200).sum()), 100)
        finally:
            r.close()


if __name__ == "__main__":
    unittest.main()