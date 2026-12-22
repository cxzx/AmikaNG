"""0.24.0：正常模式深度思考（deepthink）测试。"""
from __future__ import annotations

import unittest


class _Resp:
    def __init__(self, content, model="fake-model"):
        self.content = content
        self.model = model
        self.raw = {}


class _Backend:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on or set()

    def chat(self, messages, *, max_tokens=None, temperature=None, **kw):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        n = len(self.calls)
        if n in self.fail_on:
            raise RuntimeError("boom")
        return _Resp(f"stage-{n}-answer")


class DeepThinkTests(unittest.TestCase):
    def test_should_deep_think_modes_and_triggers(self):
        from amika_ng import deepthink as dt
        self.assertFalse(dt.should_deep_think("你好", {}))
        self.assertFalse(dt.should_deep_think("跳个舞", {}))
        self.assertTrue(dt.should_deep_think("请分析一下为什么这个方案会失败", {}))
        self.assertFalse(dt.should_deep_think("请分析一下为什么这个方案会失败", {}, mode_override="off"))
        self.assertTrue(dt.should_deep_think("你好", {}, mode_override="deep"))
        st = dt.deep_think_status({})
        self.assertTrue(st["enabled"])
        self.assertEqual(st["mode"], "auto")
        self.assertIn("深度思考", dt.format_deep_think_status(st))

    def test_run_deep_think_three_stages_and_context(self):
        from amika_ng import deepthink as dt
        be = _Backend()
        base = [{"role": "system", "content": "人设"}, {"role": "user", "content": "历史"}]
        res = dt.run_deep_think("为什么天空是蓝色的？", backend=be, base_messages=base,
                                depth=3, show_stages=True)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["deep"])
        self.assertEqual(res["passes"], 3)
        self.assertEqual([s["stage"] for s in res["stages"]], ["plan", "solve", "verify"])
        self.assertEqual(res["answer"], "stage-3-answer")
        self.assertEqual(res["model"], "fake-model")
        # 每个阶段都带上了原始上下文
        for c in be.calls:
            roles = [m["role"] for m in c["messages"]]
            self.assertEqual(roles[0], "system")
            self.assertIn("历史", c["messages"][1]["content"])

    def test_depth_one_and_four(self):
        from amika_ng import deepthink as dt
        be1 = _Backend()
        r1 = dt.run_deep_think("计算 1+1", backend=be1, depth=1)
        self.assertTrue(r1["ok"])
        self.assertEqual([s["stage"] for s in r1["stages"]], ["solve"])
        be4 = _Backend()
        r4 = dt.run_deep_think("设计一套方案", backend=be4, depth=4)
        self.assertTrue(r4["ok"])
        self.assertEqual([s["stage"] for s in r4["stages"]], ["plan", "solve", "verify", "finalize"])
        self.assertEqual(r4["answer"], "stage-4-answer")

    def test_verify_failure_falls_back_to_draft(self):
        from amika_ng import deepthink as dt
        be = _Backend(fail_on={3})
        res = dt.run_deep_think("分析问题", backend=be, depth=3)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["answer"], "stage-2-answer")
        self.assertFalse(res["stages"][2]["ok"])
        self.assertIn("boom", res["stages"][2].get("error", ""))

    def test_normal_mode_assistant_auto_and_forced_deep_think(self):
        from amika_ng import deepthink as dt
        from amika_ng.pet_assistant import PetAssistant

        class _Router:
            def __init__(self):
                self.n = 0
                self.modes = []

            def chat(self, messages, *, max_tokens=None, temperature=None, **kw):
                self.n += 1
                self.modes.append(messages[-1]["content"][:20])
                return _Resp(f"深答-{self.n}")

        class _SuperBody:
            def chat(self, text, **kw):
                return {"ok": True, "text": "你好呀", "source": "amika-human-chat", "model": "human-chat"}

        router = _Router()
        asst = PetAssistant({"thinking": {"enabled": True, "mode": "auto", "passes": 3}},
                            router=router, auto_speak=False, superbody=_SuperBody())
        r = asst.handle("请深入分析为什么这个方案会失败，并给出改进设计")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["deep_think"], r)
        self.assertEqual(r["source"], "deepthink")
        self.assertEqual(r["thinking_stages"], ["plan", "solve", "verify"])
        self.assertEqual(router.n, 3)
        # 简单问候不走深度思考
        r2 = asst.handle("你好")
        self.assertEqual(router.n, 3)
        self.assertFalse(r2.get("deep_think"))
        # 强制深度思考命令
        r3 = asst.handle("/深度思考 帮我想想这个问题怎么解决")
        self.assertTrue(r3.get("deep_think"))
        self.assertEqual(router.n, 6)
        # 模式切换与状态
        s1 = asst.handle("/深度思考 状态")
        self.assertEqual(s1["kind"], "thinking")
        s2 = asst.handle("/深度思考 开")
        self.assertIn("deep", s2["text"])
        self.assertEqual(dt.should_deep_think("你好", {}, mode_override=asst._deep_mode), True)


if __name__ == "__main__":
    unittest.main()