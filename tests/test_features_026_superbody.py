"""0.26.0：Amika-Super 超级多模态统一层（大脑-感官-记忆-语音-身体）测试。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

from amika_ng import superbody as sbm
from amika_ng.pet_assistant import PetAssistant
from amika_ng.vision import ImageFrame


def _write_wav(path: Path, seconds: float = 0.15, sr: int = 16000) -> Path:
    n = int(sr * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * n)
    return path


def _ppm_frame(path: Path) -> Path:
    w, h = 96, 64
    rgb = bytearray()
    for y in range(h):
        for x in range(w):
            rgb += bytes(((x * 3) % 256, (y * 4) % 256, ((x + y) * 2) % 256))
    ImageFrame(w, h, bytes(rgb)).save_ppm(path)
    return path


class _Mem:
    def __init__(self):
        self.items = []
        self.messages = []
        self.db_path = ":memory:"
        self.closed = False

    def search(self, query, k=8, **kw):
        return [{"id": 7, "content": "用户喜欢俄式红茶"}] if self.items or True else []

    def add_memory(self, content, title="", kind="note", source="", tags=None):
        self.items.append({"content": content, "title": title, "kind": kind, "source": source})
        return len(self.items)

    def list_memories(self, limit=200, **kw):
        return list(self.items)

    def add_message(self, role, content, meta=None):
        self.messages.append({"role": role, "content": content, "meta": meta or {}})
        return len(self.messages)

    def close(self):
        self.closed = True


class _Companion:
    def __init__(self):
        self.calls = []
        self.state = "idle"
        self.expression = "neutral"

    def set_state(self, state):
        self.calls.append(("state", state))
        self.state = state

    def set_expression(self, expr):
        self.calls.append(("expression", expr))
        self.expression = expr

    def do_action(self, action, duration=None):
        self.calls.append(("action", action))
        return True

    def say(self, text, duration=6.0, **kw):
        self.calls.append(("say", text))

    def set_level(self, level):
        self.calls.append(("level", level))

    def status(self):
        return {"state": self.state, "renderer": {"engine": "test-gl"}}


class _Vision:
    def __init__(self, path):
        self.path = path
        self.calls = []

    def grab_camera(self, index=None, image_path=None):
        self.calls.append(("camera", index))
        return ImageFrame.from_file(self.path)

    def grab_screen(self, region=None):
        self.calls.append(("screen", region))
        return ImageFrame.from_file(self.path)


class _NoCamVision:
    def grab_camera(self, index=None, image_path=None):
        raise RuntimeError("no camera device")

    def grab_screen(self, region=None):
        raise RuntimeError("no screen")


class _ASR:
    name = "fake-self-asr"

    def __init__(self, text="你好，艾米卡"):
        self.text = text

    def transcribe_wav(self, wav_path):
        return self.text


class _TTS:
    name = "fake-self-tts"

    def __init__(self):
        self.calls = []

    def synthesize(self, text, lang="zh-CN", out_wav=None, voice=None):
        self.calls.append((text, lang))
        p = Path(out_wav)
        _write_wav(p)
        return p


class _FakeRouter:
    def __init__(self):
        self.messages = None

    def chat(self, messages, **kw):
        self.messages = messages
        from amika_ng.backends.base import ChatResult
        return ChatResult(content="来自测试路由器：艾米卡在。", model="fake-model", raw={"source": "fake"})


class SuperBodyModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ppm = _ppm_frame(self.dir / "frame.ppm")
        self.wav = _write_wav(self.dir / "in.wav")
        self.base_cfg = {
            "supermode": {"enabled": True, "engine": "lite", "tier": "lite", "store_dir": str(self.dir / "sm")},
            "superbody": {
                "enabled": True, "memory_enabled": True, "body_enabled": True, "auto_emotion": True,
                "frame_dir": str(self.dir / "frames"), "audio_dir": str(self.dir / "audio"),
                "vad_enabled": False,
                "chat_casual_selfchat": False,  # 本文件验证大脑直连接线，闲聊快路径另有专测
            },
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_lists_unified_capabilities_and_self_voice(self):
        sb = sbm.SuperMultimodal({"superbody": {"memory_enabled": False}},
                                 vision=_Vision(self.ppm))
        st = sb.status()
        self.assertTrue(st["ok"])
        self.assertTrue(st["unified"])
        for cap in ("vision_camera", "vision_screen", "long_term_memory", "self_asr", "self_tts",
                    "live2d_body", "realtime_voice", "image_condition"):
            self.assertIn(cap, st["capabilities"])
        self.assertTrue(st["components"]["asr"]["self_available"])
        self.assertTrue(st["components"]["tts"]["self_available"])
        self.assertTrue(any("原型" in b for b in st["boundaries"]))
        sb.close()

    def test_camera_condition_memory_body_and_persistence(self):
        mem = _Mem()
        comp = _Companion()
        vis = _Vision(self.ppm)
        sb = sbm.SuperMultimodal(self.base_cfg, memory=mem, companion=comp, vision=vis)
        out = sb.chat("你看到什么了？", camera=True, max_tokens=64, temperature=0.0)
        self.assertTrue(out["ok"], out)
        self.assertTrue(out["multimodal"])
        self.assertIn("image_condition", out["modalities"])
        self.assertTrue(out["image_condition"].startswith("[图像:"))
        self.assertEqual(out["perception"]["source"], "camera")
        self.assertEqual(vis.calls[0][0], "camera")
        self.assertTrue(Path(out["perception"]["path"]).is_file())
        self.assertTrue(out["memory_hits"])
        self.assertTrue(any(m["role"] == "assistant" for m in mem.messages))
        self.assertEqual(mem.messages[0]["meta"]["multimodal"], True)
        self.assertTrue(comp.calls)  # 超模型输出后统一驱动身体表情/动作
        self.assertEqual(comp.state, "idle")
        sb.close()

    def test_look_camera_and_graceful_no_camera(self):
        mem = _Mem()
        comp = _Companion()
        sb = sbm.SuperMultimodal(self.base_cfg, memory=mem, companion=comp, vision=_Vision(self.ppm))
        out = sb.look("前面有什么？", source="camera")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["kind"], "look")
        self.assertEqual(out["vision_source"] if "vision_source" in out else out["source_kind"], "camera")
        self.assertIn("摄像头内容：", out["text"])
        self.assertGreater(out["frame"]["width"], 0)
        sb.close()

        sb2 = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), companion=_Companion(), vision=_NoCamVision())
        bad = sb2.look(None, source="camera")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["kind"], "look")
        self.assertIn("摄像头", bad["text"])
        self.assertIn("no camera", bad["text"])
        sb2.close()

    def test_self_asr_only_no_local_fallback(self):
        sb = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), asr=_ASR("自研识别结果"))
        res = sb.transcribe(self.wav)
        self.assertTrue(res["ok"])
        self.assertEqual(res["backend"], "self")
        self.assertEqual(res["text"], "自研识别结果")
        self.assertFalse(res["fallback"])
        sb.close()

        class _EmptyAsr:
            def transcribe_wav(self, wav_path):
                return "   "

        # 纯自研模式（asr_fallback=False）：空结果不回退，如实报错
        cfg = {"superbody": dict(self.base_cfg["superbody"], asr_fallback=False)}
        sb2 = sbm.SuperMultimodal(cfg, memory=_Mem(), asr=_EmptyAsr())
        res2 = sb2.transcribe(self.wav)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["backend"], "self")
        self.assertEqual(res2["text"], "")
        self.assertFalse(res2["fallback"])
        self.assertIn("自研 ASR", res2["error"])
        sb2.close()

    def test_self_tts_only_no_local_fallback(self):
        sb = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), tts=_TTS())
        out = sb.synthesize("你好，我是艾米卡。", lang="zh-CN")
        self.assertTrue(out["ok"])
        self.assertEqual(out["backend"], "self")
        self.assertEqual(out["engine"], "fake-self-tts")
        self.assertTrue(Path(out["audio"]).is_file())
        sb.close()

        class _BadTts:
            def synthesize(self, *a, **k):
                raise RuntimeError("boom tts")

        sb2 = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), tts=_BadTts())

        def fake_vs(text, **kw):
            p = Path(kw["out_path"])
            _write_wav(p)
            return {"audio": str(p), "engine": "fallback-local"}

        with mock.patch("amika_ng.voice_studio.synthesize", side_effect=fake_vs) as m:
            out2 = sb2.synthesize("备用声音")
        self.assertFalse(out2["ok"])
        self.assertEqual(out2["backend"], "self")
        self.assertFalse(out2["fallback"])
        self.assertIn("boom tts", out2["error"])
        m.assert_not_called()
        sb2.close()

    def test_brain_resolves_to_self_supermodel_without_local_router(self):
        class _Router:
            def chat(self, *a, **k):
                raise AssertionError("不应回退本地路由模型")

        sb = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), router=_Router())
        b = sb.resolve_brain()
        self.assertIsNotNone(b)
        self.assertEqual(getattr(b, "provider_type", ""), "amika_super")
        sb.close()

    def test_say_drives_lipsync_and_body_state(self):
        comp = _Companion()
        sb = sbm.SuperMultimodal(self.base_cfg, memory=_Mem(), companion=comp, tts=_TTS())

        def fake_play(audio, **kw):
            self.assertTrue(Path(audio).is_file())
            cb = kw.get("on_level")
            if cb:
                cb(0.5)

        with mock.patch("amika_ng.interpret.tts.wav_levels", return_value=[0.2, 0.6]), \
                mock.patch("amika_ng.interpret.tts.play_wav", side_effect=fake_play) as play:
            info = sb.say("你好呀")
        self.assertTrue(info["ok"])
        self.assertTrue(info["played"])
        play.assert_called_once()
        states = [c[1] for c in comp.calls if c[0] == "state"]
        self.assertIn("speaking", states)
        self.assertIn("idle", states)
        self.assertTrue(any(c[0] == "level" for c in comp.calls))
        sb.close()

    def test_listen_once_and_realtime_loop(self):
        mem = _Mem()
        sb = sbm.SuperMultimodal(self.base_cfg, memory=mem, asr=_ASR("我饿了"),
                                 recorder=lambda secs: str(self.wav),
                                 brain=mock.Mock())
        from amika_ng.backends.base import ChatResult
        sb._brain.chat.return_value = ChatResult(content="那我们去吃点东西吧！", model="fake",
                                                 raw={"source": "fake"})
        out = sb.listen_once(seconds=1, speak=False)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["kind"], "voice")
        self.assertEqual(out["transcript"], "我饿了")
        self.assertEqual(out["asr"]["backend"], "self")
        self.assertEqual(out["text"], "那我们去吃点东西吧！")
        self.assertTrue(mem.messages)

        results = []
        sb2 = sbm.SuperMultimodal(self.base_cfg, memory=mem, asr=_ASR("你好"),
                                  recorder=lambda secs: str(self.wav), brain=sb._brain)
        self.assertTrue(sb2.start_realtime(seconds=0.1, max_turns=2, speak=False, on_result=results.append))
        deadline = time.time() + 5
        while sb2.realtime_status()["running"] and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(results), 2)
        self.assertEqual(sb2.realtime_status()["turns"], 2)
        sb2.close()
        sb.close()

    def test_pet_assistant_uses_superbody_for_chat_camera_and_status(self):
        cfg = json.loads(json.dumps(self.base_cfg))
        cfg["superbody"]["memory_enabled"] = False
        cfg["superbody"]["chat_fallback"] = False  # 接线测试：关闭质量门，避免随机回退干扰 source 断言
        cfg["superbody"]["chat_casual_selfchat"] = False  # 接线测试：关闭闲聊快路径，验证大脑直连
        comp = _Companion()
        mem = _Mem()
        a = PetAssistant(cfg, companion=comp, memory=mem, auto_speak=False)
        a.superbody._vision = _Vision(self.ppm)

        class _WiringBrain:  # 确定性大脑：本测试验证接线，不依赖真实大脑输出质量
            def chat(self, messages, **kw):
                from amika_ng.backends.base import ChatResult
                return ChatResult(content="你好呀，艾米卡在。", model="amika-super-1",
                                  raw={"source": "amika_super"})
        a.superbody._brain = _WiringBrain()
        r = a.handle("看下摄像头")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["kind"], "look")
        self.assertTrue(r.get("superbody"))
        self.assertEqual(r.get("vision_source"), "camera")
        self.assertTrue(r.get("multimodal"))
        self.assertIn("摄像头内容：", r["text"])
        self.assertIn(("state", "thinking"), comp.calls)

        r2 = a.handle("你好")
        self.assertTrue(r2["ok"])
        self.assertTrue(r2.get("superbody"))
        self.assertEqual(r2.get("source"), "amika_super")
        self.assertEqual(len(a._history), 4)

        st = a.handle("/超级多模态")
        self.assertEqual(st["kind"], "status")
        self.assertTrue(st["status"]["unified"])
        rt = a.handle("/realtime stop")
        self.assertEqual(rt["kind"], "realtime")
        a.close()


class SuperBodyCliTests(unittest.TestCase):
    def test_cli_superbody_status_and_chat_json(self):
        from amika_ng import cli
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            cfg = {
                "supermode": {"enabled": True, "engine": "lite", "tier": "lite",
                              "store_dir": str(Path(td) / "sm")},
                "superbody": {"enabled": True, "memory_enabled": False, "body_enabled": False,
                              "frame_dir": str(Path(td) / "frames")},
            }
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["superbody", "status", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0, buf.getvalue())
            st = json.loads(buf.getvalue())
            self.assertTrue(st["unified"])
            self.assertIn("superbody", cli.build_parser().format_help())

            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = cli.main(["superbody", "chat", "你好", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc2, 0, buf2.getvalue())
            out = json.loads(buf2.getvalue())
            self.assertTrue(out["ok"])
            self.assertTrue(out["text"].strip())
            self.assertTrue(out["modalities"])


if __name__ == "__main__":
    unittest.main()
