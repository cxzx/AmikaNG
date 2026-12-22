import unittest

from amika_ng.backends.base import ChatResult
from amika_ng.interpret.translator import (TranslationError, Translator, language_name,
                                           same_language)


class FakeRouter:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        reply = self.replies.pop(0) if self.replies else ""
        return ChatResult(content=reply, model="fake-model")


class FailingRouter:
    def chat(self, messages, **kwargs):
        raise RuntimeError("backend down")


class TranslatorTests(unittest.TestCase):
    def test_language_helpers(self):
        self.assertTrue(same_language("zh-CN", "zh"))
        self.assertFalse(same_language("en-US", "ru-RU"))
        self.assertIn("Russian", language_name("ru-RU"))
        self.assertIn("Simplified Chinese", language_name("zh-CN"))

    def test_translate_restores_placeholders(self):
        router = FakeRouter(["合同价值为 [[0]]，签署日期为 [[1]]。"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US")
        result = tr.translate("The contract is worth $1,200, signed on 2026-12-20.")
        self.assertIn("$1,200", result.text)
        self.assertIn("2026-12-20", result.text)
        self.assertFalse(result.uncertain)
        self.assertEqual(result.confidence, 1.0)
        self.assertEqual(result.model, "fake-model")
        # 提示词里应包含占位符保持规则
        system = router.calls[0][0]["content"]
        self.assertIn("[[0]]", system)

    def test_glossary_term_is_forced(self):
        router = FakeRouter(["[[0]] 今天发布了新版本。"])
        terms = [{"term": "AmikaNG", "translation": "阿米卡NG", "lang": "zh-CN"}]
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US", terms=terms)
        result = tr.translate("AmikaNG released a new version today.")
        self.assertTrue(result.text.startswith("阿米卡NG"))
        self.assertFalse(result.uncertain)

    def test_missing_placeholder_marks_uncertain(self):
        router = FakeRouter(["总数是四十二"])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US")
        result = tr.translate("The total is 42")
        self.assertTrue(result.uncertain)
        self.assertLess(result.confidence, 1.0)
        self.assertTrue(any("missing_placeholders" in n for n in result.notes))

    def test_missing_number_after_restore_marks_uncertain(self):
        router = FakeRouter(["总数是 [[0]] 但数字丢了"])  # 占位符还原成功
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US")
        result = tr.translate("The total is 42 and 7 items")
        self.assertTrue(result.uncertain)
        self.assertTrue(any("missing_numbers" in n for n in result.notes))

    def test_same_language_skips_router(self):
        router = FakeRouter(["SHOULD NOT BE USED"])
        tr = Translator(router, target_lang="en-US", source_lang="en-US")
        result = tr.translate("hello world")
        self.assertEqual(result.text, "hello world")
        self.assertEqual(router.calls, [])
        self.assertIn("same_language_skip", result.notes)

    def test_empty_text(self):
        router = FakeRouter([])
        tr = Translator(router, target_lang="zh-CN")
        self.assertEqual(tr.translate("   ").text, "")
        self.assertEqual(router.calls, [])

    def test_router_failure_raises_translation_error(self):
        tr = Translator(FailingRouter(), target_lang="zh-CN", source_lang="en-US")
        with self.assertRaises(TranslationError):
            tr.translate("hello")

    def test_back_translation_check(self):
        router = FakeRouter([
            "你好世界，会议在 [[0]] 开始",
            "Hello world, the meeting starts at 10:00",
        ])
        tr = Translator(router, target_lang="zh-CN", source_lang="en-US", back_check=True)
        result = tr.translate("Hello world, the meeting starts at 10:00")
        self.assertIn("10:00", result.text)
        self.assertEqual(len(router.calls), 2)
        self.assertTrue(any("back_similarity" in n for n in result.notes))
        self.assertFalse(result.uncertain)


if __name__ == "__main__":
    unittest.main()