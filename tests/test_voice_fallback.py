"""语音交流质量门与回退测试：ASR 退化→Whisper 回退；大脑退化回复→自研拟人聊天回退。"""
from __future__ import annotations

import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from amika_ng import superbody as sbm
from amika_ng.backends.base import ChatResult


def _write_wav(path: Path, seconds: float = 0.15, sr: int = 16000) -> Path:
    n = int(sr * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\x00\x00" * n)
    return path


class _ASR:
    name = "fake-self-asr"

    def __init__(self, text):
        self.text = text

    def transcribe_wav(self, wav_path):
        return self.text


class _Router:
    def __init__(self, content):
        self.content = content

    def chat(self, messages, **kw):
        return ChatResult(content=self.content, model="fake", raw={"source": "fake"})


class DegenerateTextTests(unittest.TestCase):
    def test_degenerate(self):
        for bad in ("", "{", "（）", "啊", "哈哈哈哈", "  "):
            self.assertTrue(sbm._degenerate_text(bad), bad)
        for good in ("你好", "我心情挺好的", "OK的", "Спокойной ночи"):
            self.assertFalse(sbm._degenerate_text(good), good)

    def test_asr_usable(self):
        for bad in ("と", "emyrtsvn", "", "x"):
            self.assertFalse(sbm._asr_text_usable(bad, "zh"), bad)
        for good in ("你好，今天天气很好", "hello world", "Привет", "打扰了二位"):
            self.assertTrue(sbm._asr_text_usable(good, None), good)


class AsrFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = _write_wav(Path(self.tmp.name) / "in.wav")
        self.cfg = {"superbody": {"enabled": True, "memory_enabled": False, "vad_enabled": False}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_self_good_no_fallback(self):
        body = sbm.SuperBody(self.cfg, asr=_ASR("你好，今天天气很好"))
        with mock.patch.object(body, "_whisper_fallback", side_effect=AssertionError("不应回退")):
            info = body.transcribe(self.wav, language="zh")
        self.assertTrue(info["ok"])
        self.assertEqual(info["backend"], "self")
        self.assertFalse(info["fallback"])

    def test_degenerate_self_falls_back(self):
        body = sbm.SuperBody(self.cfg, asr=_ASR("emyrtsvn"))
        with mock.patch.object(body, "_whisper_fallback", return_value=("你好，今天天气很好", "whisper.cpp/test")):
            info = body.transcribe(self.wav, language="zh")
        self.assertTrue(info["ok"])
        self.assertEqual(info["backend"], "whisper_cpp")
        self.assertTrue(info["fallback"])
        self.assertEqual(info["self_text"], "emyrtsvn")
        self.assertEqual(info["text"], "你好，今天天气很好")

    def test_fallback_disabled(self):
        cfg = {"superbody": {"enabled": True, "memory_enabled": False, "asr_fallback": False}}
        body = sbm.SuperBody(cfg, asr=_ASR("と"))
        info = body.transcribe(self.wav, language="zh")
        self.assertFalse(info["ok"])
        self.assertEqual(info["backend"], "self")

    def test_fallback_failure_reported(self):
        body = sbm.SuperBody(self.cfg, asr=_ASR("と"))
        with mock.patch.object(body, "_whisper_fallback", side_effect=RuntimeError("no binary")):
            info = body.transcribe(self.wav, language="zh")
        self.assertFalse(info["ok"])
        self.assertIn("Whisper 回退失败", info["error"])


class ChatFallbackTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"superbody": {
            "enabled": True, "memory_enabled": False, "remember_messages": False,
            "anthropomorphic": False, "human_chat": False, "auto_emotion": False,
            "control_tokens": False, "inject_protocol": False, "auto_tools": False,
        }}

    def test_degenerate_reply_falls_back_to_selfchat(self):
        body = sbm.SuperBody(self.cfg, brain=_Router("{"))
        out = body.chat("你好，今天天气很好")
        self.assertTrue(out["ok"])
        self.assertTrue(out["fallback"])
        self.assertEqual(out["source"], "selfchat_fallback")
        self.assertFalse(sbm._degenerate_text(out["text"]))

    def test_normal_reply_unchanged(self):
        body = sbm.SuperBody(self.cfg, brain=_Router("我心情挺好的，你呢？"))
        out = body.chat("你今天心情怎么样")
        self.assertTrue(out["ok"])
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], "我心情挺好的，你呢？")

    def test_fallback_disabled_keeps_raw(self):
        cfg = {"superbody": dict(self.cfg["superbody"], chat_fallback=False)}
        body = sbm.SuperBody(cfg, brain=_Router("{"))
        out = body.chat("你好")
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], "{")


class FluencyGateTests(unittest.TestCase):
    """通顺度门：自研字级二元组统计 + 相对回退 + 中文混西里尔硬信号。"""

    def setUp(self):
        self.cfg = {"superbody": {
            "enabled": True, "memory_enabled": False, "remember_messages": False,
            "anthropomorphic": False, "human_chat": False, "auto_emotion": False,
            "control_tokens": False, "inject_protocol": False, "auto_tools": False,
        }}

    def test_load_and_score_on_fixture_corpus(self):
        import json
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "corpus.jsonl"
            rows = [{"text": t} for t in (
                "今天天气很好，适合出去走走。", "我觉得这个想法不错，可以试试看。",
                "这件事我建议你先列个清单，再逐项处理。", "我懂你的意思。你自己是怎么想的？",
            )]
            p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
            model = sbm._load_fluency_model([p])
            self.assertIsNotNone(model)
            self.assertIsNone(sbm._fluency_score("你好", model))  # 二元组不足，不判
            good = sbm._fluency_score("今天天气很好，适合出去走走。", model)
            bad = sbm._fluency_score("高败或发货清求果影除日。", model)
            self.assertIsNotNone(good)
            self.assertIsNotNone(bad)
            self.assertLess(bad, good)

    def test_missing_corpus_disables_gate(self):
        cfg = {"superbody": dict(self.cfg["superbody"], chat_fluency_corpus=["Z:/不存在/corpus.jsonl"])}
        body = sbm.SuperBody(cfg, brain=_Router("高败或发货清求果影除日。"))
        out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertFalse(out["fallback"])  # 语料缺失时通顺度门不判，不误回退

    def test_cyrillic_mixed_zh_reply_falls_back(self):
        body = sbm.SuperBody(self.cfg, brain=_Router("我ter气，先进аде 通务过的程。"))
        out = body.chat("你今天心情怎么样", lang="zh-CN")
        self.assertTrue(out["fallback"])
        self.assertEqual(out["source"], "selfchat_fallback")

    def test_relative_gate_falls_back_only_when_much_worse(self):
        scores = {"高败或发货清求果影除日。": -8.75}
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({"x": 1}, {"x": 1})), \
             mock.patch.object(sbm, "_fluency_score",
                               side_effect=lambda t, m: scores.get(t, -6.4)):
            body = sbm.SuperBody(self.cfg, brain=_Router("高败或发货清求果影除日。"))
            out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertTrue(out["fallback"])
        self.assertEqual(out["source"], "selfchat_fallback")

    def test_relative_gate_catches_near_threshold_gibberish(self):
        # 实测漏网变体：sb=-7.45 vs 候选 -6.40，差 1.05 ≥ 边际 1.0 → 回退
        scores = {"高败或发通会保留你保留水。": -7.45}
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({"x": 1}, {"x": 1})), \
             mock.patch.object(sbm, "_fluency_score",
                               side_effect=lambda t, m: scores.get(t, -6.4)):
            body = sbm.SuperBody(self.cfg, brain=_Router("高败或发通会保留你保留水。"))
            out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertTrue(out["fallback"])

    def test_relative_gate_keeps_comparable_reply(self):
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({"x": 1}, {"x": 1})), \
             mock.patch.object(sbm, "_fluency_score", return_value=-7.2):
            body = sbm.SuperBody(self.cfg, brain=_Router("我觉得这个想法不错，可以试试看。"))
            out = body.chat("你觉得这个方案行吗", lang="zh-CN")
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], "我觉得这个想法不错，可以试试看。")


if __name__ == "__main__":
    unittest.main()
