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

    def test_asr_mixed_script_gibberish_rejected(self):
        # 真实人声实测：原型 ASR 的多文字家族混排乱码必须判不可用（zh 与 auto 均然）
        for bad in ("иs是alrerrlelimкamecyr", "rleo吗eоniorнesevaeedнài",
                    "оerte모jiiociuuaoseiealhsмelala사anyう"):
            self.assertFalse(sbm._asr_text_usable(bad, "zh"), bad)
            self.assertFalse(sbm._asr_text_usable(bad, None), bad)
        self.assertTrue(sbm._asr_text_usable("Привет как дела", None))   # 纯俄语仍可用
        self.assertFalse(sbm._asr_text_usable("你好привет", "zh"))       # 汉混西里尔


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
            "control_tokens": False, "inject_protocol": False, "auto_tools": False, "chat_casual_selfchat": False,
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
            "control_tokens": False, "inject_protocol": False, "auto_tools": False, "chat_casual_selfchat": False,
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

    def test_low_coverage_gibberish_falls_back(self):
        # 探针实测：无重复/无生僻字的纯汉字乱码，二元组覆盖率 0.357 < 0.4 → 相对门（0 边际）
        body = sbm.SuperBody(self.cfg, brain=_Router("高败或发货清的留你保留一下来法。"))
        out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertTrue(out["fallback"])
        self.assertEqual(out["source"], "selfchat_fallback")

    def test_coverage_helper(self):
        model = ({"你好": 1, "好呀": 1, "呀吗": 1}, {"你": 1, "好": 1, "呀": 1, "吗": 1})
        self.assertEqual(sbm._bigram_coverage("你好呀吗", model), 1.0)
        self.assertIsNone(sbm._bigram_coverage("你好呀", model))  # 二元组不足不判
        self.assertIsNone(sbm._bigram_coverage("你好呀吗", None))

    def test_structural_gibberish_falls_back(self):
        # 探针实测漏网变体：符号/拉丁噪声与协议括号泄漏、汉字占比过低
        for bad in ("[{} SRTMT y-10]", "月通过的变先确任全成把文本1] inpudi:200000}]"):
            body = sbm.SuperBody(self.cfg, brain=_Router(bad))
            out = body.chat("你好呀", lang="zh-CN")
            self.assertTrue(out["fallback"], bad)
            self.assertEqual(out["source"], "selfchat_fallback")

    def test_zh_reply_with_numbers_or_english_kept(self):
        # 隔离结构门：通顺度分数置为高于下限，只验证数字/英文混排不被误杀
        with mock.patch.object(sbm, "_fluency_score", return_value=-6.0):
            for good in ("建议每天走30分钟，坚持一个月。", "用Python写个脚本就行"):
                body = sbm.SuperBody(self.cfg, brain=_Router(good))
                out = body.chat("给我个建议", lang="zh-CN")
                self.assertFalse(out["fallback"], good)
                self.assertEqual(out["text"], good)

    def test_nonadjacent_repeat_triggers_gate_but_reduplication_kept(self):
        # "保留你保留"=非相邻重复（退化）；"考虑考虑"=相邻动词重叠（合法）
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({}, {})), \
             mock.patch.object(sbm, "_fluency_score",
                               side_effect=lambda t, m: -7.45 if "保留你保留" in t else -6.4):
            body = sbm.SuperBody(self.cfg, brain=_Router("高败或发通会保留你保留水。"))
            out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertTrue(out["fallback"])
        with mock.patch.object(sbm, "_fluency_score", return_value=-6.0):
            body = sbm.SuperBody(self.cfg, brain=_Router("让我考虑考虑再答复你。"))
            out = body.chat("这事怎么办", lang="zh-CN")
        self.assertFalse(out["fallback"])

    def test_oov_char_triggers_relative_gate_above_floor(self):
        # 实测漏网变体含语料外生僻字"袃"：即使分数高于下限，OOV 也进入相对门（margin=0）
        reply = "高败或效通过的权袃号安全，避。"
        uni = {c: 1 for c in reply if "\u4e00" <= c <= "\u9fff" and c != "袃"}
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({}, uni)), \
             mock.patch.object(sbm, "_fluency_score",
                               side_effect=lambda t, m: -6.8 if t == reply else -6.4):
            body = sbm.SuperBody(self.cfg, brain=_Router(reply))
            out = body.chat("打扰了，我有一事相求", lang="zh-CN")
        self.assertTrue(out["fallback"])

    def test_no_oov_above_floor_keeps_reply(self):
        reply = "我觉得这个想法不错，可以试试看。"
        uni = {c: 1 for c in reply if "\u4e00" <= c <= "\u9fff"}
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({}, uni)), \
             mock.patch.object(sbm, "_fluency_score", return_value=-6.8):
            body = sbm.SuperBody(self.cfg, brain=_Router(reply))
            out = body.chat("你觉得这个方案行吗", lang="zh-CN")
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], reply)

    def test_relative_gate_keeps_comparable_reply(self):
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({"x": 1}, {"x": 1})), \
             mock.patch.object(sbm, "_fluency_score", return_value=-7.2):
            body = sbm.SuperBody(self.cfg, brain=_Router("我觉得这个想法不错，可以试试看。"))
            out = body.chat("你觉得这个方案行吗", lang="zh-CN")
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], "我觉得这个想法不错，可以试试看。")


class CasualRouteTests(unittest.TestCase):
    """闲聊快路径：明确意图直接走自研聊天器；开放问题仍交给超模型。"""

    def setUp(self):
        self.cfg = {"superbody": {
            "enabled": True, "memory_enabled": False, "remember_messages": False,
            "anthropomorphic": False, "human_chat": False, "auto_emotion": False,
            "control_tokens": False, "inject_protocol": False, "auto_tools": False,
        }}

    def test_casual_intent_skips_brain(self):
        body = sbm.SuperBody(self.cfg, brain=_Router("高败或发货清求果影除日。"))
        with mock.patch.object(body, "_call_brain", side_effect=AssertionError("闲聊不应调用大脑")):
            out = body.chat("你好呀", lang="zh-CN")
        self.assertTrue(out["ok"])
        self.assertEqual(out["source"], "selfchat_casual")
        self.assertFalse(sbm._degenerate_text(out["text"]))

    def test_open_query_uses_brain(self):
        cfg = {"superbody": dict(self.cfg["superbody"], chat_fluency_gate=False)}
        body = sbm.SuperBody(cfg, brain=_Router("量子纠缠是两粒子状态关联的现象。"))
        out = body.chat("量子纠缠是什么", lang="zh-CN")
        self.assertTrue(out["ok"])
        self.assertEqual(out["text"], "量子纠缠是两粒子状态关联的现象。")

    def test_casual_disabled_uses_brain(self):
        cfg = {"superbody": dict(self.cfg["superbody"], chat_casual_selfchat=False)}
        body = sbm.SuperBody(cfg, brain=_Router("你好呀，我在呢。"))
        out = body.chat("你好呀", lang="zh-CN")
        self.assertEqual(out["text"], "你好呀，我在呢。")


class WavPathTests(unittest.TestCase):
    def test_ensure_wav_returns_absolute_path(self):
        # whisper-cli 以 binary 目录为 cwd 运行，相对输入路径会退出码2（实测根因）
        from amika_ng.interpret.asr import ensure_wav_16k_mono
        with tempfile.TemporaryDirectory() as td:
            wav = _write_wav(Path(td) / "abs.wav")
            out = ensure_wav_16k_mono(wav)
            self.assertTrue(out.is_absolute())
            rel = Path("data") / "diag_voice" / "rel_probe.wav"
            rel.parent.mkdir(parents=True, exist_ok=True)
            _write_wav(rel)
            try:
                out2 = ensure_wav_16k_mono(rel)
                self.assertTrue(out2.is_absolute())
            finally:
                rel.unlink(missing_ok=True)


class GateContractRegressionTests(unittest.TestCase):
    """全量回归暴露的两处契约修复：人格追踪不被闲聊快路径绕过；数字事实回复不被统计门误替换。"""

    def setUp(self):
        self.cfg = {"superbody": {
            "enabled": True, "memory_enabled": False, "remember_messages": False,
            "human_chat": False, "auto_emotion": False,
            "control_tokens": False, "inject_protocol": False, "auto_tools": False,
        }}

    def test_casual_does_not_bypass_persona_tracking(self):
        # anthropomorphic 默认 True：人格/情绪注入须走大脑，闲聊快路径不得绕过
        body = sbm.SuperBody(self.cfg, brain=_Router("你好呀，我在呢。"))
        out = body.chat("你好呀", lang="zh-CN")
        self.assertEqual(out["text"], "你好呀，我在呢。")
        self.assertNotEqual(out["source"], "selfchat_casual")

    def test_numeric_factual_reply_kept_despite_low_coverage(self):
        cfg = {"superbody": dict(self.cfg["superbody"], anthropomorphic=False)}
        reply = "保本点是 34 件，也就是营业额 1700 元。"
        with mock.patch.object(sbm, "_load_fluency_model", return_value=({"x": 1}, {"x": 1})), \
             mock.patch.object(sbm, "_fluency_score", return_value=-6.0), \
             mock.patch.object(sbm, "_bigram_coverage", return_value=0.1):
            body = sbm.SuperBody(cfg, brain=_Router(reply))
            out = body.chat("卖多少钱才能回本？", lang="zh-CN")
        self.assertFalse(out["fallback"])
        self.assertEqual(out["text"], reply)


if __name__ == "__main__":
    unittest.main()

