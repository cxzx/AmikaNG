import json
import unittest
from pathlib import Path

from amika_ng.i18n import (DEFAULT_LOCALE, I18n, SUPPORTED_LOCALES, available_locales,
                           locale_dir, normalize_locale)


def _flatten(data, prefix=""):
    keys = set()
    for k, v in data.items():
        full = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            keys |= _flatten(v, full)
        else:
            keys.add(full)
    return keys


class I18nTests(unittest.TestCase):
    def test_normalize_locale(self):
        self.assertEqual(normalize_locale("zh_CN"), "zh-CN")
        self.assertEqual(normalize_locale("ru"), "ru-RU")
        self.assertEqual(normalize_locale("en-us"), "en-US")
        self.assertIsNone(normalize_locale("auto"))
        self.assertIsNone(normalize_locale(""))

    def test_switch_locale(self):
        i18n = I18n("zh-CN")
        self.assertEqual(i18n.t("tray.quit"), "退出")
        i18n.set_locale("en-US")
        self.assertEqual(i18n.t("tray.quit"), "Quit")
        i18n.set_locale("ru-RU")
        self.assertEqual(i18n.t("tray.quit"), "Выход")

    def test_format_and_fallback(self):
        i18n = I18n("en-US")
        self.assertIn("segment 3", i18n.t("interpret.translating", index=3))
        self.assertEqual(i18n.t("no.such.key"), "no.such.key")
        i18n.set_locale("xx-XX")
        self.assertEqual(i18n.locale, DEFAULT_LOCALE)

    def test_all_locales_have_same_keys(self):
        ref = None
        for code in SUPPORTED_LOCALES:
            path = locale_dir() / f"{code}.json"
            self.assertTrue(path.is_file(), path)
            data = json.loads(path.read_text(encoding="utf-8"))
            keys = _flatten(data)
            if ref is None:
                ref = keys
            else:
                self.assertEqual(ref, keys, f"{code}.json 与 zh-CN.json 的键不一致")
        self.assertEqual(len(available_locales()), len(SUPPORTED_LOCALES))


if __name__ == "__main__":
    unittest.main()