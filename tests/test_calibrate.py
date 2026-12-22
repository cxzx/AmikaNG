import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from amika_ng.backends.base import ChatResult
from amika_ng.interpret.asr import AsrSegment
from amika_ng.interpret.calibrate import (asr_error, char_error_rate, check_key_info, evaluate_case,
                                           evaluate_manifest, levenshtein, normalize_text,
                                           render_report, split_sentences, word_error_rate)


class FakeAsr:
    def __init__(self, text, detected="en"):
        self.text = text
        self.detected = detected
        self.model = Path("fake-model.bin")

    def transcribe(self, wav_path, language=None):
        return self.detected, [AsrSegment(0.0, 1.0, self.text)]


class FakeInterpreter:
    def __init__(self, asr):
        self.asr = asr

    def asr_for_mode(self, mode, store=None):
        return self.asr


class FakeTranslator:
    def __init__(self, replies):
        self.replies = list(replies)

    def translate(self, text, **kwargs):
        from amika_ng.interpret.models import TranslationResult
        out = self.replies.pop(0) if self.replies else ""
        return TranslationResult(text=out, confidence=1.0, uncertain=False)


class FakeRouter:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        return ChatResult(content=self.replies.pop(0) if self.replies else "", model="fake")


class MetricTests(unittest.TestCase):
    def test_levenshtein(self):
        self.assertEqual(levenshtein(list("kitten"), list("sitting")), 3)
        self.assertEqual(levenshtein([], ["a", "b"]), 2)
        self.assertEqual(levenshtein(["a"], ["a"]), 0)

    def test_normalize_text(self):
        self.assertEqual(normalize_text("Hello, WORLD!  你好。", "en"), "hello world 你好")
        self.assertEqual(normalize_text("Привет, мир! Ёлка", "ru"), "привет мир елка")
        self.assertEqual(normalize_text("大家 好，世界！", "zh"), "大家好世界")

    def test_cer_and_wer(self):
        cer = char_error_rate("大家好今天开会", "大家好今天开会", "zh")
        self.assertEqual(cer["rate"], 0.0)
        bad = char_error_rate("大家好今天开会", "大家今天开会", "zh")
        self.assertAlmostEqual(bad["rate"], 1 / 7, places=3)
        wer = word_error_rate("the quick brown fox", "the quick fox", "en")
        self.assertAlmostEqual(wer["rate"], 0.25, places=3)

    def test_asr_error_metric_selection(self):
        zh = asr_error("总金额是1200元", "总金额是1200元", "zh-CN")
        self.assertEqual(zh["metric"], "CER")
        self.assertEqual(zh["accuracy"], 1.0)
        en = asr_error("good morning everyone", "good morning", "en-US")
        self.assertEqual(en["metric"], "WER")
        self.assertAlmostEqual(en["accuracy"], 2 / 3, places=2)
        ru = asr_error("Встреча начнётся в десять часов", "Встреча начнется в десять часов", "ru")
        self.assertEqual(ru["metric"], "WER")
        self.assertEqual(ru["rate"], 0.0)  # ё / е 归一化

    def test_split_sentences(self):
        parts = split_sentences("Good morning. Today we review the budget. Thanks!")
        self.assertEqual(len(parts), 3)
        zh = split_sentences("大家好。今天讨论项目进度！")
        self.assertEqual(len(zh), 2)
        self.assertEqual(split_sentences("   "), [])


class KeyInfoTests(unittest.TestCase):
    def test_check_key_info_all_hit(self):
        src = "The total amount is $1,200, and the deadline is December 20, 2026."
        dst = "总金额为 $1,200，截止日期是 December 20, 2026。"
        res = check_key_info(src, dst, [{"term": "deadline", "translation": "截止日期"}], ["总金额"])
        self.assertEqual(res["fidelity"], 1.0)
        self.assertTrue(all(c["ok"] for c in res["checks"]))
        self.assertGreaterEqual(res["total"], 3)

    def test_check_key_info_reports_missing(self):
        src = "The total amount is $1,200, and the deadline is December 20, 2026."
        res = check_key_info(src, "总额很多", [{"term": "deadline", "translation": "截止日期"}], ["总金额"])
        self.assertLess(res["fidelity"], 1.0)
        self.assertTrue(any(c["kind"] == "glossary" and not c["ok"] for c in res["checks"]))
        self.assertTrue(any(c["kind"] == "protected" and not c["ok"] for c in res["checks"]))

    def test_check_key_info_no_checks_counts_as_pass(self):
        res = check_key_info("Hello there", "你好", [], [])
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["fidelity"], 1.0)

    def test_glossary_only_checked_when_term_in_source(self):
        res = check_key_info("Hello", "你好", [{"term": "budget", "translation": "预算"}])
        self.assertEqual(res["total"], 0)


class EvaluateCaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.wav").write_bytes(b"RIFF")
        self.case = {
            "id": "en-demo", "audio": "a.wav", "lang": "en", "source_lang": "en",
            "target_lang": "zh-CN", "reference": "The total is 42 dollars. Please confirm.",
            "glossary": [{"term": "confirm", "translation": "确认"}], "must_keep": ["确认"],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_evaluate_case_full_score(self):
        interp = FakeInterpreter(FakeAsr("The total is 42 dollars. Please confirm."))
        tr = FakeTranslator(["总计 42 美元。", "请确认。"])
        res = evaluate_case(self.case, {"interpret": {}}, root=self.root, manifest_dir=self.root,
                            mode="standard", interpreter=interp,
                            translator_factory=lambda case: tr)
        self.assertEqual(res["asr"]["accuracy"], 1.0)
        self.assertEqual(res["translation_fidelity"], 1.0)
        self.assertEqual(res["score"], 1.0)
        self.assertEqual(len(res["translations"]), 2)

    def test_evaluate_case_asr_error_and_missing_key_info(self):
        interp = FakeInterpreter(FakeAsr("The total is forty two dollars."))
        tr = FakeTranslator(["总额不少。", "请确认。"])
        res = evaluate_case(self.case, {"interpret": {}}, root=self.root, manifest_dir=self.root,
                            mode="standard", interpreter=interp,
                            translator_factory=lambda case: tr)
        self.assertLess(res["asr"]["accuracy"], 1.0)
        self.assertLess(res["translation_fidelity"], 1.0)
        self.assertLess(res["score"], 1.0)

    def test_evaluate_case_asr_failure_is_reported_not_raised(self):
        class BoomAsr:
            model = Path("x.bin")

            def transcribe(self, wav_path, language=None):
                raise RuntimeError("whisper missing")

        res = evaluate_case(self.case, {"interpret": {}}, root=self.root, manifest_dir=self.root,
                            mode="standard", interpreter=FakeInterpreter(BoomAsr()),
                            use_llm=False)
        self.assertEqual(res["hypothesis"], "")
        self.assertTrue(any("ASR:" in e for e in res["errors"]))
        self.assertEqual(res["translation_fidelity"], 1.0)

    def test_evaluate_case_use_llm_false(self):
        interp = FakeInterpreter(FakeAsr("The total is 42 dollars. Please confirm."))
        res = evaluate_case(self.case, {"interpret": {}}, root=self.root, manifest_dir=self.root,
                            mode="standard", interpreter=interp, use_llm=False)
        self.assertEqual(res["asr"]["accuracy"], 1.0)
        self.assertEqual(res["translations"], [])


class EvaluateManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.wav").write_bytes(b"RIFF")
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps({
            "name": "小校准集", "target": 0.98,
            "cases": [{
                "id": "c1", "audio": "a.wav", "lang": "en", "source_lang": "en",
                "target_lang": "zh-CN", "reference": "The total is 42 dollars. Please confirm.",
                "glossary": [{"term": "confirm", "translation": "确认"}], "must_keep": ["确认"],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        self.cfg = {"_config_path": str(self.root / "config.json"), "interpret": {"mode": "standard"},
                    "ui": {"locale": "zh-CN"}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_evaluate_manifest_pass_and_report(self):
        from amika_ng.interpret.pipeline import OfflineInterpreter
        fake_asr = FakeAsr("The total is 42 dollars. Please confirm.")
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", return_value=fake_asr):
            report = evaluate_manifest(self.cfg, self.manifest, mode="standard",
                                       router=FakeRouter(["总计 [[0]] 美元。", "请 [[0]]。"]))
        s = report["summary"]
        self.assertEqual(s["cases"], 1)
        self.assertEqual(s["asr_accuracy"], 1.0)
        self.assertEqual(s["translation_fidelity"], 1.0)
        self.assertEqual(s["score"], 1.0)
        self.assertTrue(s["passed"])
        text = render_report(report)
        self.assertIn("小校准集", text)
        self.assertIn("达标", text)
        self.assertIn("c1", text)

    def test_evaluate_manifest_below_target(self):
        from amika_ng.interpret.pipeline import OfflineInterpreter
        fake_asr = FakeAsr("totally wrong words here")  # WER 很高
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", return_value=fake_asr):
            report = evaluate_manifest(self.cfg, self.manifest, mode="standard", use_llm=False)
        s = report["summary"]
        self.assertFalse(s["passed"])
        self.assertGreater(s["gap_to_target"], 0.0)
        self.assertIn("未达标", render_report(report))

    def test_evaluate_manifest_only_filter_and_missing_manifest(self):
        from amika_ng.interpret.pipeline import OfflineInterpreter
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", return_value=FakeAsr("x")):
            with self.assertRaises(ValueError):
                evaluate_manifest(self.cfg, self.manifest, use_llm=False, only="nope")
        with self.assertRaises(FileNotFoundError):
            evaluate_manifest(self.cfg, self.root / "missing.json")


if __name__ == "__main__":
    unittest.main()