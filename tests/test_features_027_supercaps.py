"""0.27.0：超级能力中枢（全模块并入统一调度 + 原生控制 token + JSON 工具调用）测试。"""
from __future__ import annotations

import contextlib
import io
import json
import math
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

from amika_ng.backends.base import ChatResult
from amika_ng.pet_assistant import PetAssistant
from amika_ng.superbody import SuperMultimodal
from amika_ng.selfmodel.capabilities import (CAPABILITY_SPECS, CapabilityDispatcher,
                                        parse_control_tokens, parse_tool_calls)


class _Brain:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append(messages)
        text = self.replies.pop(0) if self.replies else "好的。"
        return ChatResult(content=text, model="fake-super", raw={"source": "fake"})


class _Companion:
    def __init__(self):
        self.calls = []
        self.state = "idle"

    def set_state(self, s):
        self.calls.append(("state", s)); self.state = s

    def set_expression(self, e):
        self.calls.append(("expression", e))

    def do_action(self, a, duration=None):
        self.calls.append(("action", a)); return True

    def set_gaze(self, g):
        self.calls.append(("gaze", g)); return True

    def set_level(self, lv):
        self.calls.append(("level", lv))

    def say(self, text, **kw):
        self.calls.append(("say", text))

    def status(self):
        return {"state": self.state}


class _Mem:
    def __init__(self):
        self.messages = []
        self.db_path = ":memory:"

    def search(self, q, k=4, **kw):
        return []

    def add_memory(self, content, **kw):
        return 1

    def list_memories(self, limit=50, **kw):
        return [{"content": "x"}]

    def add_message(self, role, content, meta=None):
        self.messages.append((role, content, meta or {}))


class SuperCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {
            "superbody": {"enabled": True, "memory_enabled": False, "body_enabled": True,
                          "auto_tools": True, "tool_rounds": 1, "control_tokens": True},
            "vision": {"enabled": False},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_specs_registered_and_modules_available(self):
        hub = CapabilityDispatcher(self.cfg)
        st = hub.status()
        self.assertTrue(st["ok"])
        self.assertGreaterEqual(st["total"], 60)
        self.assertEqual(st["available"], st["total"])
        self.assertGreaterEqual(len(st["categories"]), 9)
        names = {s["name"] for s in CAPABILITY_SPECS}
        for must in ("agent.run", "think.deep", "memory.remember", "vision.camera", "voice.transcribe",
                     "body.perform", "image.generate", "design.scaffold", "story.create", "doc.make",
                     "doc.latex", "book.answer", "code.generate", "repair.diagnose", "research.stats",
                     "business.calc", "business.scan", "apps.launch", "sys.info", "home.discover", "ui.surfaces"):
            self.assertIn(must, names)
        self.assertEqual(hub.list("语音") and len(hub.list("语音")) > 0, True)

    def test_builtin_and_generic_invocation(self):
        comp = _Companion()
        sb = SuperMultimodal(self.cfg, companion=comp, memory=_Mem())
        r = sb.invoke_capability("business.calc", {"action": "breakeven", "fixed_costs": 1000,
                                                   "price": 50, "unit_cost": 20})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["breakeven_units"], 34)
        self.assertEqual(r["result"]["breakeven_revenue"], 1700.0)
        r2 = sb.invoke_capability("think.status")
        self.assertTrue(r2["ok"], r2)
        r3 = sb.invoke_capability("voice.selfvoice_status")
        self.assertTrue(r3["ok"], r3)
        r4 = sb.invoke_capability("body.perform", {"expression": "happy", "action": "nod", "gaze": "left"})
        self.assertTrue(r4["ok"], r4)
        self.assertIn(("expression", "happy"), comp.calls)
        self.assertIn(("action", "nod"), comp.calls)
        self.assertIn(("gaze", "left"), comp.calls)
        r5 = sb.invoke_capability("memory.remember", {"content": "测试记忆"})
        self.assertTrue(r5["ok"], r5)
        self.assertFalse(sb.invoke_capability("no.such.capability")["ok"])
        sb.close()

    def test_high_risk_requires_host_confirmation(self):
        sb = SuperMultimodal(self.cfg, memory=_Mem())
        r = sb.invoke_capability("sys.perform", {"action": "power", "op": "shutdown"})
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_confirm"))
        r2 = sb.invoke_capability("sys.perform", {"action": "power", "op": "shutdown"}, confirm=True)
        self.assertTrue(r2.get("needs_confirm"))
        r3 = sb.invoke_capability("apps.install", {"name": "notepad"})
        self.assertTrue(r3.get("needs_confirm"))
        sb.close()

    def test_control_tokens_parse_and_drive_body(self):
        text, ctrl = parse_control_tokens("好呀～[情绪:happy][表情:smile][动作:nod][视线:left]")
        self.assertEqual(text, "好呀～")
        self.assertEqual(ctrl["emotion"], "happy")
        self.assertEqual(ctrl["expression"], "smile")
        self.assertEqual(ctrl["action"], "nod")
        self.assertEqual(ctrl["gaze"], "left")
        comp = _Companion()
        sb = SuperMultimodal(self.cfg, companion=comp, memory=_Mem(),
                             brain=_Brain(["交给我吧[情绪:happy][动作:nod][视线:left]"]))
        out = sb.chat("帮我一下")
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "交给我吧")
        self.assertEqual(out["control_tokens"]["emotion"], "happy")
        self.assertIn(("expression", "happy"), comp.calls)
        self.assertIn(("action", "nod"), comp.calls)
        self.assertIn(("gaze", "left"), comp.calls)
        sb.close()

    def test_tool_calls_auto_execute_and_followup(self):
        brain = _Brain([
            '我来算一下：{"tool":"business.calc","args":{"action":"breakeven","fixed_costs":1000,'
            '"price":50,"unit_cost":20}}',
            "保本点是 34 件，也就是营业额 1700 元。[动作:nod]",
        ])
        comp = _Companion()
        sb = SuperMultimodal(self.cfg, companion=comp, memory=_Mem(), brain=brain)
        out = sb.chat("卖多少钱才能回本？")
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["tool_calls"])
        self.assertEqual(out["tool_rounds"], 1)
        self.assertTrue(out["tool_results"][0]["ok"])
        self.assertEqual(out["tool_results"][0]["result"]["breakeven_units"], 34)
        self.assertEqual(out["text"], "保本点是 34 件，也就是营业额 1700 元。")
        self.assertEqual(len(brain.calls), 2)
        follow_msg = brain.calls[1][-1]["content"]
        self.assertIn("breakeven_units", follow_msg)
        self.assertEqual(out["control_tokens"]["action"], "nod")
        sb.close()

    def test_dangerous_model_tool_call_not_auto_confirmed(self):
        brain = _Brain([
            '{"tool":"sys.perform","args":{"action":"power","op":"shutdown"}}',
            "这个操作需要你确认后才能执行。",
        ])
        sb = SuperMultimodal(self.cfg, memory=_Mem(), brain=brain)
        out = sb.chat("关机")
        self.assertTrue(out["ok"], out)
        tr = out["tool_results"][0]
        self.assertFalse(tr["ok"])
        self.assertTrue(tr.get("needs_confirm"))
        sb.close()

    def test_parse_tool_calls_formats(self):
        txt, calls = parse_tool_calls('前文\n```json\n{"tool":"business.calc","args":{"action":"market"}}\n```\n后文')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["tool"], "business.calc")
        self.assertIn("前文", txt)
        self.assertNotIn("business.calc", txt)
        txt2, calls2 = parse_tool_calls('{"tool_calls":[{"name":"business.calc","arguments":{"action":"market"}}]}')
        self.assertEqual(calls2[0]["tool"], "business.calc")

    def test_vad_endpoint_trim_and_silence_gate(self):
        from amika_ng.superbody import SuperMultimodal

        def _wav(path: Path, samples):
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(array("h", samples).tobytes())
            return path

        sr = 16000
        silence_a = [0] * int(sr * 0.30)
        tone = [int(9000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(int(sr * 0.50))]
        silence_b = [0] * int(sr * 0.30)
        voice_wav = _wav(Path(self.tmp.name) / "voice.wav", silence_a + tone + silence_b)
        silent_wav = _wav(Path(self.tmp.name) / "silent.wav", [0] * int(sr * 0.9))

        class _Asr:
            calls = 0
            def transcribe_wav(self, p):
                _Asr.calls += 1
                return "你好"

        cfg = {"superbody": {"enabled": True, "memory_enabled": False, "vad_enabled": True,
                             "audio_dir": str(Path(self.tmp.name) / "audio"), "vad_threshold": 0.01},
               "vision": {"enabled": False}}
        sb = SuperMultimodal(cfg, memory=_Mem(), brain=_Brain(["收到"]), asr=_Asr(),
                             recorder=lambda secs: str(voice_wav))
        out = sb.listen_once(seconds=1, speak=False)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["vad"]["has_speech"])
        self.assertTrue(out["vad"]["segments"])
        self.assertLess(out["vad"]["kept_seconds"], 0.9)
        self.assertGreater(out["vad"]["kept_seconds"], 0.35)
        self.assertEqual(out["transcript"], "你好")
        self.assertEqual(_Asr.calls, 1)

        sb2 = SuperMultimodal(cfg, memory=_Mem(), brain=_Brain(["不该被调用"]), asr=_Asr(),
                              recorder=lambda secs: str(silent_wav))
        bad = sb2.listen_once(seconds=1, speak=False)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "vad_silence")
        self.assertIn("VAD", bad["text"])
        self.assertEqual(_Asr.calls, 1)  # 静音未送 ASR
        sb.close(); sb2.close()

    def test_assistant_capability_commands(self):
        comp = _Companion()
        a = PetAssistant(self.cfg, companion=comp, memory=_Mem(), auto_speak=False, brain=_Brain(["ok"]))
        r = a.handle("/能力")
        self.assertTrue(r["ok"])
        self.assertEqual(r["kind"], "capabilities")
        self.assertIn("超级能力中枢", r["text"])
        r2 = a.handle('/能力 business.calc {"action":"breakeven","fixed_costs":1000,"price":50,"unit_cost":20}')
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2["result"]["result"]["breakeven_units"], 34)
        r3 = a.handle("/超级多模态")
        self.assertIn("能力中枢", r3["text"])
        a.close()


class SuperCapabilityCliTests(unittest.TestCase):
    def test_cli_capabilities_and_invoke(self):
        from amika_ng import cli
        with tempfile.TemporaryDirectory() as td:
            cfgp = Path(td) / "config.json"
            cfgp.write_text(json.dumps({"superbody": {"memory_enabled": False, "body_enabled": False}}), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["superbody", "capabilities", "--json", "--config", str(cfgp)])
            self.assertEqual(rc, 0, buf.getvalue())
            st = json.loads(buf.getvalue())
            self.assertGreaterEqual(st["total"], 60)
            self.assertEqual(st["available"], st["total"])
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = cli.main(["superbody", "invoke", "--name", "business.calc", "--args",
                                '{"action":"market_sizing","total_market":100000,"sam_ratio_pct":30,"som_ratio_pct":10}',
                                "--json", "--config", str(cfgp)])
            self.assertEqual(rc2, 0, buf2.getvalue())
            out = json.loads(buf2.getvalue())
            self.assertTrue(out["ok"])
            self.assertEqual(out["result"]["som"], 3000.0)


if __name__ == "__main__":
    unittest.main()