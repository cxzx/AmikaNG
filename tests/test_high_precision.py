import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from amika_ng.backends.base import ChatResult
from amika_ng.interpret import languages
from amika_ng.interpret.asr import AsrSegment, TwoPassAsr, WhisperCppAsr
from amika_ng.interpret.highprec import (build_asr_prompt, collect_hotwords, domain_context,
                                          ensure_high_model, high_precision_status,
                                          normalize_hotwords, resolve_asr_models)
from amika_ng.interpret.pipeline import OfflineInterpreter, build_store
from amika_ng.interpret.translator import Translator, language_name, supported_languages
from amika_ng.interpret.zhconv import to_simplified


class SeqRouter:
    """按顺序返回预设回复的假路由；用完返回空串。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        content = self.replies.pop(0) if self.replies else ""
        return ChatResult(content=content, model="fake-model")


class FakeStore:
    def __init__(self, hits=None, terms=None):
        self.hits = list(hits or [])
        self.terms = list(terms or [])
        self.queries = []

    def search(self, query, k=8, **kwargs):
        self.queries.append(query)
        return self.hits[:k]

    def list_terms(self, lang=None):
        return list(self.terms)


class FakeAsr:
    def __init__(self, text, detected="en"):
        self.text = text
        self.detected = detected
        self.model = Path("fake-model.bin")

    def transcribe(self, wav_path, language=None):
        return self.detected, [AsrSegment(0.0, 1.0, self.text)]


class LanguagesTests(unittest.TestCase):
    def test_registry_covers_all_whisper_languages(self):
        choices = languages.language_choices()
        self.assertEqual(len(choices), 100)
        auto = languages.language_choices(include_auto=True)
        self.assertEqual(auto[0][0], "auto")
        for code in ("zh", "en", "ru", "ja", "ko", "de", "fr", "es", "ar", "hi", "sw", "vi", "uk", "yue", "haw"):
            self.assertTrue(languages.is_supported(code), code)
        self.assertEqual(languages.to_bcp47("zh"), "zh-CN")
        self.assertEqual(languages.to_bcp47("en-US"), "en-US")
        self.assertEqual(languages.to_whisper_code("ru-RU"), "ru")
        self.assertEqual(languages.to_whisper_code("auto"), "auto")
        self.assertEqual(languages.normalize_lang("zh_CN"), "zh")

    def test_translator_language_names_extended(self):
        self.assertIn("Simplified Chinese", language_name("zh-CN"))
        self.assertIn("Traditional Chinese", language_name("zh-TW"))
        self.assertIn("Russian", language_name("ru-RU"))
        self.assertIn("Swahili", language_name("sw"))
        self.assertIn("Japanese", language_name("ja-JP"))
        self.assertGreaterEqual(len(supported_languages()), 100)

    def test_piper_voice_catalog_and_tts_helpers(self):
        self.assertGreaterEqual(len(languages.PIPER_VOICES), 25)
        self.assertIn("zh", languages.PIPER_VOICES)
        self.assertIn("ja", languages.PIPER_VOICES)
        paths = languages.tts_voice_paths({"zh-CN": "a.onnx", "en-US": "b.onnx", "ru-RU": "c.onnx"})
        self.assertEqual(paths["zh"], "a.onnx")
        self.assertTrue(languages.PIPER_BASE_URL.startswith("https://"))

    def test_cli_languages_json(self):
        from amika_ng.cli import build_parser
        from argparse import Namespace
        from amika_ng.cli import cmd_languages
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cmd_languages(Namespace(json=True))
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["count"], 100)
        self.assertTrue(all(row["asr"] and row["translate"] for row in data["languages"]))

    @unittest.skipUnless(sys.platform == "win32", "zhconv 使用 Windows LCMapStringW")
    def test_zhconv_simplifies_traditional(self):
        self.assertEqual(to_simplified("我們討論報告"), "我们讨论报告")
        self.assertEqual(to_simplified("总金额"), "总金额")
        self.assertEqual(to_simplified(""), "")


class HotwordTests(unittest.TestCase):
    def test_normalize_hotwords_string_and_list(self):
        words = normalize_hotwords("阿米卡，张伟；Amika, ВНЖ、阿米卡")
        self.assertEqual(words, ["阿米卡", "张伟", "Amika", "ВНЖ"])
        self.assertEqual(normalize_hotwords([{"term": "A"}, {"text": "B"}, "A"]), ["A", "B"])
        self.assertEqual(normalize_hotwords(None), [])

    def test_build_asr_prompt_language_specific_and_bounded(self):
        zh = build_asr_prompt("以下是普通话的句子。", ["阿米卡", "张伟"], "zh-CN")
        self.assertIn("可能出现的专名与术语", zh)
        self.assertIn("阿米卡", zh)
        en = build_asr_prompt("", ["Amika", "Alice"], "en-US")
        self.assertIn("Proper nouns", en)
        long_prompt = build_asr_prompt("x" * 200, ["A" * 50], "en")
        self.assertEqual(long_prompt, "x" * 200)  # 预算不够时不再追加

    def test_collect_hotwords_config_and_store(self):
        cfg = {"interpret": {"target_lang": "zh-CN", "hotwords": ["阿米卡"], "asr": {"hotwords": ["张伟"]}}}
        store = FakeStore(terms=[{"term": "ВНЖ", "translation": "居留许可"}, {"term": "阿米卡", "translation": "x"}])
        words = collect_hotwords(cfg, store, "zh-CN")
        self.assertEqual(words, ["阿米卡", "张伟", "ВНЖ"])

    def test_domain_context_filters_low_scores(self):
        store = FakeStore(hits=[{"title": "预算会议", "content": "总金额 1200 元", "score": 0.5},
                                {"title": "无关", "content": "xxx", "score": 0.01}])
        ctx = domain_context(store, "总金额多少", "zh-CN", k=2)
        self.assertIn("预算会议", ctx)
        self.assertNotIn("无关", ctx)
        self.assertEqual(domain_context(None, "x"), "")
        self.assertEqual(domain_context(store, ""), "")


class TwoPassPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        asr_dir = self.root / "runtime" / "asr"
        (asr_dir / "models").mkdir(parents=True)
        (asr_dir / "whisper-cli.exe").write_bytes(b"fake")
        (asr_dir / "models" / "ggml-base-q5_1.bin").write_bytes(b"GGUF")
        (asr_dir / "models" / "ggml-large-v3-turbo-q5_0.bin").write_bytes(b"GGUF")
        self.cfg = {
            "_config_path": str(self.root / "config.json"),
            "memory": {"enabled": True, "db_path": "data/test.db"},
            "interpret": {
                "mode": "high_precision", "source_lang": "auto", "target_lang": "zh-CN",
                "hotwords": ["阿米卡"], "back_check": True, "verify": True,
                "asr": {
                    "binary": "runtime/asr/whisper-cli.exe",
                    "model": "runtime/asr/models/ggml-base-q5_1.bin",
                    "model_high": "runtime/asr/models/ggml-large-v3-turbo-q5_0.bin",
                },
                "meeting": {"export_dir": "output/meetings"},
            },
            "ui": {"locale": "zh-CN"},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_high_precision_builds_two_pass_asr_with_hotword_prompt(self):
        store = FakeStore(terms=[{"term": "ВНЖ", "translation": "居留许可"}])
        interp = OfflineInterpreter(self.cfg, store=store, router=None)
        asr = interp.asr_for_mode("high_precision")
        self.assertIsInstance(asr, TwoPassAsr)
        self.assertEqual(asr.model.name, "ggml-large-v3-turbo-q5_0.bin")
        self.assertIn("阿米卡", asr.accurate.prompt)
        self.assertIn("ВНЖ", asr.accurate.prompt)
        self.assertTrue(any("高精度两遍识别已启用" in n for n in interp.notes))
        # 标准模式不加载大模型、也不注入热词
        std = interp.asr_for_mode("standard")
        self.assertIsInstance(std, WhisperCppAsr)
        self.assertEqual(std.prompt, "")

    def test_high_precision_translator_verify_and_back_check_enabled(self):
        store = FakeStore(terms=[{"term": "Amika", "translation": "阿米卡", "lang": "zh-CN"}])
        router = SeqRouter([])
        interp = OfflineInterpreter(self.cfg, store=store, router=router)
        tr_high = interp.build_translator(store, mode="high_precision", source_lang="en", target_lang="zh-CN")
        self.assertTrue(tr_high.verify)
        self.assertTrue(tr_high.back_check)
        tr_std = interp.build_translator(store, mode="standard", source_lang="en", target_lang="zh-CN")
        self.assertFalse(tr_std.verify)
        self.assertFalse(tr_std.back_check)

    def test_high_precision_status_report(self):
        status = high_precision_status(self.cfg, FakeStore(terms=[{"term": "ВНЖ", "translation": "居留许可"}]))
        self.assertTrue(status["two_pass_ready"])
        self.assertEqual(status["languages_supported"], 100)
        self.assertGreaterEqual(status["hotword_count"], 2)
        self.assertGreaterEqual(status["piper_voice_catalog"], 25)

    def test_resolve_asr_models_and_ensure_high_model_existing(self):
        binary, fast, high = resolve_asr_models(self.cfg)
        self.assertTrue(binary.is_file() and fast.is_file() and high.is_file())
        self.assertEqual(ensure_high_model(self.cfg), high)

    def test_auto_download_flag_only_when_enabled(self):
        cfg = json.loads(json.dumps(self.cfg))
        (self.root / "runtime" / "asr" / "models" / "ggml-large-v3-turbo-q5_0.bin").unlink()
        interp = OfflineInterpreter(cfg, store=FakeStore(), router=None)
        asr = interp.asr_for_mode("high_precision")
        self.assertIsInstance(asr, WhisperCppAsr)
        self.assertTrue(any("退回标准模型" in n for n in interp.notes))
        # 开启 auto_download_high 但下载失败时也退回标准模型而不是崩溃
        cfg["interpret"]["asr"]["auto_download_high"] = True
        from unittest import mock
        interp2 = OfflineInterpreter(cfg, store=FakeStore(), router=None)
        with mock.patch("amika_ng.interpret.highprec.ensure_high_model", side_effect=RuntimeError("offline")):
            asr2 = interp2.asr_for_mode("high_precision")
        self.assertIsInstance(asr2, WhisperCppAsr)
        self.assertTrue(any("下载失败" in n for n in interp2.notes))

    def test_high_precision_result_reports_module_flags(self):
        wav = self.root / "a.wav"
        wav.write_bytes(b"RIFFfake")
        store = build_store(self.cfg)
        try:
            router = SeqRouter(["译文 [[0]]", "译文 [[0]]"])  # 两句翻译
            # 关闭纪要生成，避免额外 LLM 调用
            interp = OfflineInterpreter(self.cfg, store=store, router=router)
            interp.asr_for_mode = lambda mode: FakeAsr("The total is 42.")
            result = interp.transcribe_file(wav, mode="high_precision", generate_minutes=False, export=False)
            hp = result["high_precision"]
            self.assertEqual(hp["mode"], "high_precision")
            self.assertFalse(hp["two_pass"])  # FakeAsr 不是 TwoPassAsr
            self.assertTrue(hp["verify"])
            self.assertTrue(hp["domain_memory"])
            self.assertIn("阿米卡", hp["hotwords"])
            self.assertIn("42", result["segments"][0]["translated_text"])
        finally:
            store.close()


class TranslatorVerifyTests(unittest.TestCase):
    def test_verify_retries_with_strict_prompt_and_picks_better(self):
        router = SeqRouter(["总数是四十二", "总数为 [[0]] 元"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US", verify=True, retries=1)
        res = tr.translate("The total is 42 yuan")
        self.assertEqual(res.text, "总数为 42 元")
        self.assertFalse(res.uncertain)
        self.assertEqual(len(router.calls), 2)
        self.assertIn("STRICT MODE", router.calls[1][0]["content"])
        self.assertTrue(any("high_precision_retry=1" in n for n in res.notes))

    def test_verify_keeps_best_when_retry_worse(self):
        router = SeqRouter(["总数是 [[0]]", "仍然没有占位符"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US", verify=True, retries=1)
        res = tr.translate("The total is 42")
        self.assertEqual(res.text, "总数是 42")
        self.assertFalse(res.uncertain)

    def test_verify_disabled_by_default_no_retry(self):
        router = SeqRouter(["总数是四十二"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US")
        res = tr.translate("The total is 42 yuan")
        self.assertTrue(res.uncertain)
        self.assertEqual(len(router.calls), 1)

    def test_verify_with_back_check_retries(self):
        router = SeqRouter([
            "你好世界，会议在 [[0]] 开始",
            "Hello world, meeting starts today",   # 回译丢数字 → back_check_low
            "你好世界，会议在 [[0]] 开始",          # 严格模式重译
            "Hello world, the meeting starts at 10:00",
        ])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US",
                        back_check=True, verify=True, retries=1)
        res = tr.translate("Hello world, the meeting starts at 10:00")
        self.assertIn("10:00", res.text)
        self.assertEqual(len(router.calls), 4)
        self.assertTrue(any("high_precision_retry=1" in n for n in res.notes))

    def test_verify_handles_retry_failure_gracefully(self):
        class FlakyRouter:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return ChatResult(content="总数是四十二", model="fake")
                raise RuntimeError("backend hiccup")
        tr = Translator(FlakyRouter(), target_lang="zh-CN", source_lang="en-US", verify=True, retries=1)
        res = tr.translate("The total is 42 yuan")
        self.assertTrue(res.uncertain)
        self.assertTrue(any("retry_failed" in n for n in res.notes))

    def test_verify_does_not_retry_when_first_ok(self):
        router = SeqRouter(["总数为 [[0]] 元"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US", verify=True, retries=1)
        res = tr.translate("The total is 42 yuan")
        self.assertEqual(len(router.calls), 1)
        self.assertFalse(any("high_precision_retry" in n for n in res.notes))


class SettingsFormInterpTests(unittest.TestCase):
    def test_interpret_fields_roundtrip(self):
        from amika_ng.settings_ui import apply_form, form_from_config, _language_options
        cfg = {
            "providers": [{"name": "local", "type": "local_llama", "enabled": True}],
            "ui": {"locale": "zh-CN"},
            "interpret": {"mode": "high_precision", "source_lang": "ru-RU", "target_lang": "en-US",
                          "hotwords": ["Амика", "ВНЖ"]},
        }
        form = form_from_config(cfg)
        self.assertEqual(form["interpret_mode"], "high_precision")
        self.assertEqual(form["interpret_source"], "ru-RU")
        self.assertEqual(form["interpret_target"], "en-US")
        self.assertEqual(form["interpret_hotwords"], "Амика，ВНЖ")
        form2 = dict(form)
        form2.update({"interpret_mode": "hybrid", "interpret_source": "ja-JP",
                      "interpret_target": "zh-CN", "interpret_hotwords": "阿米卡, ВНЖ，预算;阿米卡"})
        out = apply_form(cfg, form2)
        self.assertEqual(out["interpret"]["mode"], "hybrid")
        self.assertEqual(out["interpret"]["source_lang"], "ja-JP")
        self.assertEqual(out["interpret"]["target_lang"], "zh-CN")
        self.assertEqual(out["interpret"]["hotwords"], ["阿米卡", "ВНЖ", "预算"])
        self.assertGreaterEqual(len(_language_options()), 100)


if __name__ == "__main__":
    unittest.main()