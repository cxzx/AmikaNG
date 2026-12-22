"""0.25.0：自研音色库 VoiceBank + 多语言/方言识别与同传增强测试。"""
from __future__ import annotations

import array
import csv
import io
import json
import math
import shutil
import tempfile
import unittest
import wave
import zipfile
import zlib
from pathlib import Path


def _write_sine(path, freq=220.0, sr=16000, seconds=0.4, amp=0.4):
    n = int(sr * seconds)
    arr = array.array("h", [int(amp * 32767 * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)])
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(arr.tobytes())


class VoiceBankTests(unittest.TestCase):
    def test_builtin_and_alias_resolution(self):
        from amika_ng import voicebank as vb
        self.assertGreaterEqual(len(vb.BUILTIN_VOICES), 12)
        self.assertEqual(vb.resolve_voice("小龙女")["id"], "longnv")
        self.assertEqual(vb.resolve_voice("御姐")["id"], "moli_yujie")
        self.assertEqual(vb.resolve_voice("萌娃")["id"], "mengwa")
        self.assertEqual(vb.resolve_voice("自然女声")["source"], "open_reference")
        self.assertIsNone(vb.resolve_voice("原始"))

    def test_default_voice_switch_and_persistence(self):
        from amika_ng import voicebank as vb
        with tempfile.TemporaryDirectory() as td:
            cfg = {"voicebank": {"dir": td}}
            v = vb.set_default_voice("茉莉 · 甜声", cfg)
            self.assertEqual(v["id"], "moli_tianmei")
            self.assertEqual(vb.default_voice(cfg)["id"], "moli_tianmei")
            st = vb.voicebank_status(cfg)
            self.assertEqual(st["current"], "moli_tianmei")
            self.assertIn("voicebank", vb.format_voices(config=cfg).lower())

    def test_compile_reference_and_amvoice_container(self):
        from amika_ng import voicebank as vb
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            wav = td / "ref.wav"
            _write_sine(wav, freq=260.0, seconds=0.35)
            cfg = {"voicebank": {"dir": str(td / "voices")}}
            res = vb.compile_reference(wav, "我的参考音色", voice_id="my_ref", config=cfg)
            self.assertTrue(res["ok"])
            f = Path(res["file"])
            self.assertTrue(f.is_file())
            self.assertEqual(f.read_bytes()[:8], vb.MAGIC)
            prof, coeffs = vb.read_amvoice(f)
            self.assertEqual(prof["id"], "my_ref")
            self.assertEqual(prof["source"], "compiled_reference")
            self.assertGreater(len(coeffs), 8)
            self.assertIn("f0_hz", res["analysis"])
            got = vb.resolve_voice("我的参考音色", cfg)
            self.assertIsNotNone(got)
            self.assertEqual(got["id"], "my_ref")
            self.assertTrue(any(v["id"] == "my_ref" for v in vb.list_voices(cfg)))

    def test_process_wav_changes_timbre_but_keeps_duration(self):
        from amika_ng import voicebank as vb
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "in.wav"
            _write_sine(src, freq=200.0, seconds=0.35)
            out1 = td / "longnv.wav"
            out2 = td / "male.wav"
            i1 = vb.process_wav(src, out1, "longnv")
            i2 = vb.process_wav(src, out2, "qingnian_nan")
            self.assertTrue(out1.is_file() and out2.is_file())
            self.assertLess(abs(i1["duration_out_s"] - i1["duration_in_s"]), 0.1)
            self.assertLess(abs(i2["duration_out_s"] - i2["duration_in_s"]), 0.1)
            self.assertNotEqual(out1.read_bytes(), out2.read_bytes())
            self.assertNotEqual(out1.read_bytes(), src.read_bytes())
            # 变声后仍是有效 WAV
            with wave.open(str(out1), "rb") as w:
                self.assertEqual(w.getsampwidth(), 2)
                self.assertGreater(w.getnframes(), 1000)

    def test_import_pack_maps_metadata_to_clean_self_developed_voices(self):
        from amika_ng import voicebank as vb
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            pack = td / "pack"
            pack.mkdir()
            rows = [{"taskid": "1", "name": "御女茉莉1:1简", "description": "", "voicetype": "7"},
                    {"taskid": "2", "name": "茉莉定制抖音原版", "description": "", "voicetype": "7"},
                    {"taskid": "3", "name": "客户端内置主语音包", "description": "", "voicetype": "2"},
                    {"taskid": "4", "name": "萌娃语音", "description": "", "voicetype": "7"}]
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=["taskid", "name", "description", "voicetype"])
            w.writeheader()
            w.writerows(rows)
            (pack / "pcvoicedata.dat").write_bytes(zlib.compress(buf.getvalue().encode("utf-8")))
            (pack / "opaque.dat").write_bytes(b"BDETTSDOMAINVERSION10001" + b"\x00" * 20000)
            cfg = {"voicebank": {"dir": str(td / "voices")}}
            res = vb.import_pack(pack, config=cfg, name_prefix="demo")
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(len(res["created"]), 4)
            self.assertEqual(res["opaque_dat"], 1)
            names = " ".join(v["name"] for v in res["created"])
            for bad in ("巨霪", "烧浪"):
                self.assertNotIn(bad, names)
            for v in res["created"]:
                self.assertEqual(v["source"], "pack_inspired")
                self.assertTrue((Path(cfg["voicebank"]["dir"]) / (v["id"] + vb.VOICE_EXT)).is_file())
            self.assertTrue(any(v["id"].startswith("demo_") for v in vb.list_voices(cfg)))

    def test_bundled_pack_voices_exist(self):
        from amika_ng import voicebank as vb
        ids = {v["id"] for v in vb.list_voices({})}
        # 随包编译的语音包映射音色（由上传资料映射生成）
        self.assertIn("moli_pack_yujie", ids)
        self.assertIn("moli_pack_tianmei", ids)
        self.assertIn("moli_mengwa", ids)
        self.assertEqual(vb.resolve_voice("moli_pack_yujie")["source"], "pack_inspired")


class LinguaBoostTests(unittest.TestCase):
    def test_global_language_detection(self):
        from amika_ng import lingua_boost as lb
        cases = [
            ("Hello, please tell me how this works and thanks", "en"),
            ("Hola, ¿cómo estás? Gracias por la ayuda", "es"),
            ("Bonjour, comment allez-vous? Merci beaucoup", "fr"),
            ("Hallo, wie geht es dir? Danke für die Hilfe", "de"),
            ("Привет, как это работает? Спасибо", "ru"),
            ("Привіт, дякую, це добре, що як", "uk"),
            ("你好，请问这是什么意思？", "zh"),
            ("こんにちは、これは何ですか？", "ja"),
            ("안녕하세요, 이것은 무엇입니까?", "ko"),
            ("مرحبا، كيف حالك؟ شكرا", "ar"),
            ("नमस्ते, आप कैसे हैं?", "hi"),
            ("สวัสดีครับ สบายดีไหม", "th"),
        ]
        for text, want in cases:
            got = lb.detect_language(text)
            self.assertEqual(got["lang"], want, f"{text!r} -> {got}")

    def test_chinese_dialects_detection_and_normalization(self):
        from amika_ng import lingua_boost as lb
        samples = {
            "yue": "唔该晒，你系唔系知道点解佢冇嚟？",
            "sichuan": "你在爪子哦？这个巴适得很，要得，莫得问题。",
            "northeast": "老铁，你咋整的？嘎哈呢？贼拉好。",
            "wu": "侬好，阿拉勿晓得哪能白相，谢谢侬。",
            "minnan": "歹势，呷饱未？阮厝真水。",
            "hakka": "捱同你讲，佢冇屋下，得闲来做么个。",
        }
        for want, txt in samples.items():
            got = lb.detect_dialect(txt)
            self.assertEqual(got["dialect"], want, f"{txt!r} -> {got}")
        nd = lb.normalize_dialect("唔该晒，你系唔系知道点解佢冇嚟？", "yue")
        self.assertIn("非常感谢", nd["text"])
        self.assertIn("是不是", nd["text"])
        self.assertIn("没有", nd["text"])
        self.assertTrue(nd["applied"])

    def test_enhance_transcript_and_review_flag(self):
        from amika_ng import lingua_boost as lb
        res = lb.enhance_transcript("唔该晒，你系唔系知道点解佢冇嚟  ？", config={"interpret": {"normalize_dialect": True}})
        self.assertTrue(res["ok"])
        self.assertEqual(res["dialect"], "yue")
        self.assertIn("非常感谢", res["text"])
        self.assertNotIn("唔该晒", res["text"])
        self.assertFalse(res["needs_review"])
        empty = lb.enhance_transcript("")
        self.assertFalse(empty["ok"])
        self.assertTrue(empty["needs_review"])
        # 热词大小写修正
        hw = lb.enhance_transcript("please open amikang and use qwen model", hotwords=["AmikaNG", "Qwen"])
        self.assertIn("AmikaNG", hw["text"])
        self.assertIn("Qwen", hw["text"])

    def test_choose_best_transcript(self):
        from amika_ng import lingua_boost as lb
        r = lb.choose_best_transcript("你好世界", "你好，世界！", first_conf=0.8, second_conf=0.95)
        self.assertEqual(r["text"], "你好，世界！")
        self.assertEqual(r["source"], "second")
        low = lb.choose_best_transcript("hello world", "completely different sentence", first_conf=0.6, second_conf=0.6)
        self.assertTrue(low["needs_review"])
        self.assertLess(low["agreement"], 0.6)
        both = lb.choose_best_transcript("same", "same")
        self.assertEqual(both["source"], "both")

    def test_status_prompt_and_coverage(self):
        from amika_ng import lingua_boost as lb
        st = lb.lingua_status()
        self.assertGreaterEqual(st["languages"], 90)
        self.assertGreaterEqual(st["dialects"], 15)
        self.assertIn("无法数学保证", st["accuracy_boundary"])
        prompt = lb.asr_prompt_hint("zh", "yue", base_prompt="", hotwords=["AmikaNG"])
        self.assertIn("粤语", prompt)
        self.assertIn("AmikaNG", prompt)


class IntegrationTests(unittest.TestCase):
    def test_tts_native_cache_key_includes_voicebank_voice(self):
        from amika_ng.interpret.tts_native import WindowsNativeTts
        a = WindowsNativeTts(voice="longnv")
        b = WindowsNativeTts(voice="mengwa")
        ka = a._cache_key("你好", "zh-CN", 0, "longnv")
        kb = b._cache_key("你好", "zh-CN", 0, "mengwa")
        self.assertNotEqual(ka, kb)
        self.assertEqual(a.voicebank_voice, "longnv")

    def test_assistant_voice_and_lingua_commands(self):
        from amika_ng import pet_assistant as pa
        from amika_ng import voicebank as vb
        with tempfile.TemporaryDirectory() as td:
            obj = object.__new__(pa.PetAssistant)
            obj.config = {"voicebank": {"dir": td}, "interpret": {"tts": {}}}
            obj._say = lambda *a, **k: None
            r = obj._voice_command("列表")
            self.assertTrue(r["ok"])
            self.assertIn("自研音色库", r["text"])
            r2 = obj._voice_command("切换 御姐")
            self.assertTrue(r2["ok"])
            self.assertEqual(vb.default_voice(obj.config)["id"], "moli_yujie")
            r3 = obj._voice_command("说 你好")
            # 没有 Windows 语音时可能失败，但应返回结构化结果而不抛异常
            self.assertIn("kind", r3)
            l1 = obj._lingua_command("识别 こんにちは、元気ですか？")
            self.assertEqual(l1["result"]["lang"], "ja")
            l2 = obj._lingua_command("方言 唔该晒，佢冇嚟")
            self.assertIn("非常感谢", l2["result"]["text"])

    def test_cli_parser_has_voicebank_and_lingua(self):
        from amika_ng.cli import build_parser
        p = build_parser()
        a = p.parse_args(["voicebank", "list"])
        self.assertEqual(a.vb_action, "list")
        b = p.parse_args(["lingua", "detect", "hello world"])
        self.assertEqual(b.lingua_action, "detect")
        c = p.parse_args(["tts", "--timbre", "mengwa", "你好"])
        self.assertEqual(c.timbre, "mengwa")


if __name__ == "__main__":
    unittest.main()