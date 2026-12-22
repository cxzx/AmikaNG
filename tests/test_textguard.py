import unittest

from amika_ng.interpret.models import TranslationResult
from amika_ng.interpret.textguard import (extract_protected, mask_text, missing_numbers,
                                         restore_text, strip_placeholders, text_similarity)


class TextGuardTests(unittest.TestCase):
    def test_extract_protected_numbers_dates_money(self):
        text = "合同金额 $1,200，日期 2026-12-20，占 15%，型号 GTX1050，时间 09:30"
        items = extract_protected(text)
        for expected in ("$1,200", "2026-12-20", "15%", "GTX1050", "09:30"):
            self.assertIn(expected, items)

    def test_extract_english_and_russian_dates(self):
        items = extract_protected("deadline is December 20, 2026 and 15 January 2027")
        self.assertIn("December 20, 2026", items)
        self.assertIn("15 January 2027", items)
        ru = extract_protected("Нужно продлить ВНЖ до 20 декабря 2026 года.")
        self.assertIn("20 декабря 2026 года", ru)
        # 整段日期占一个占位符，还原后不会出现 20月2026日 这类拆分错位
        mask = mask_text("deadline is December 20, 2026")
        self.assertEqual(len(mask.mapping), 1)
        restored, missing = restore_text("截止日期是 [[0]]", mask.mapping)
        self.assertEqual(restored, "截止日期是 December 20, 2026")
        self.assertEqual(missing, [])

    def test_mask_and_restore_numbers(self):
        text = "Invoice 2026-12-20 total $1,200 with 15% tax"
        mask = mask_text(text)
        self.assertIn("[[0]]", mask.masked)
        self.assertNotIn("2026-12-20", mask.masked)
        # 模拟 LLM：保留占位符并翻译
        reply = "发票日期 [[0]]，总额 [[1]]，税率 [[2]]"
        restored, missing = restore_text(reply, mask.mapping)
        self.assertEqual(missing, [])
        self.assertIn("2026-12-20", restored)
        self.assertIn("$1,200", restored)
        self.assertIn("15%", restored)

    def test_glossary_term_restored_as_translation(self):
        text = "The contract must be signed"
        mask = mask_text(text, [("contract", "合同")])
        self.assertNotIn("contract", mask.masked)
        self.assertIn("[[0]]", mask.masked)
        restored, missing = restore_text(mask.masked.replace("[[0]]", "[[0]]"), mask.mapping)
        self.assertIn("合同", restored)
        self.assertIn("signed", restored)
        self.assertEqual(missing, [])

    def test_missing_placeholder_reported(self):
        text = "Total is 42"
        mask = mask_text(text)
        restored, missing = restore_text("总数是", mask.mapping)
        self.assertEqual(missing, ["42"])
        self.assertEqual(restored, "总数是")

    def test_strip_placeholders_and_missing_numbers(self):
        self.assertEqual(strip_placeholders("  [[0]] hello "), "hello")
        self.assertEqual(missing_numbers("2026-12-20 15%", "日期 2026-12-20 税率 15%"), [])
        self.assertEqual(missing_numbers("2026-12-20 15%", "日期 2026-12-20"), ["15%"])

    def test_text_similarity(self):
        self.assertGreater(text_similarity("hello world", "hello world"), 0.99)
        self.assertLess(text_similarity("hello world", "完全不同"), 0.2)

    def test_translation_result_dict(self):
        res = TranslationResult(text="x", confidence=0.8, uncertain=True, notes=["n"])
        self.assertEqual(res.to_dict()["text"], "x")
        self.assertTrue(res.to_dict()["uncertain"])


if __name__ == "__main__":
    unittest.main()