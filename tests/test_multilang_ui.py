"""0.6.5 多语言测试：安装程序三语 + 设置中心界面文案资源。"""
from __future__ import annotations

import importlib.util
import json
import os
import string
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from amika_ng.i18n import SUPPORTED_LOCALES, locale_dir

ROOT = Path(__file__).resolve().parents[1]


def _fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


class InstallerL18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "installer" / "amika_installer.py"
        spec = importlib.util.spec_from_file_location("amika_installer_l18n_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.inst = mod

    def setUp(self):
        self.inst.set_language("zh-CN")

    def tearDown(self):
        self.inst.set_language("zh-CN")

    def test_strings_have_same_keys_and_fields(self):
        tables = self.inst.STRINGS
        self.assertEqual(set(tables), set(SUPPORTED_LOCALES))
        base = tables["zh-CN"]
        for code in ("en-US", "ru-RU"):
            self.assertEqual(set(tables[code]), set(base), code)
            for key, value in base.items():
                self.assertTrue(tables[code][key].strip(), f"{code}:{key}")
                self.assertEqual(_fields(tables[code][key]), _fields(value), f"{code}:{key}")

    def test_normalize_language(self):
        self.assertEqual(self.inst.normalize_language("zh"), "zh-CN")
        self.assertEqual(self.inst.normalize_language("en_us"), "en-US")
        self.assertEqual(self.inst.normalize_language("Русский"), "ru-RU")
        self.assertIsNone(self.inst.normalize_language("xx-YY"))

    def test_switch_language_texts(self):
        self.assertIn("安装程序", self.inst.tr("title", app="AmikaNG", version="9.9"))
        self.inst.set_language("en-US")
        self.assertIn("Setup", self.inst.tr("title", app="AmikaNG", version="9.9"))
        self.inst.set_language("ru-RU")
        self.assertIn("Установщик", self.inst.tr("title", app="AmikaNG", version="9.9"))
        self.assertIn("Установка", self.inst.tr("done_all", app="AmikaNG", version="9.9"))

    def test_prescan_language_and_help(self):
        lang, explicit = self.inst._prescan_language(["--lang", "en"])
        self.assertEqual((lang, explicit), ("en-US", True))
        lang, explicit = self.inst._prescan_language(["--lang=ru-RU"])
        self.assertEqual((lang, explicit), ("ru-RU", True))
        self.inst.set_language("en-US")
        help_en = self.inst.build_parser().format_help()
        self.assertIn("Install folder", help_en)
        self.assertIn("--lang", help_en)
        self.inst.set_language("ru-RU")
        help_ru = self.inst.build_parser().format_help()
        self.assertIn("Папка установки", help_ru)
        self.inst.set_language("zh-CN")
        self.assertIn("安装目录", self.inst.build_parser().format_help())

    def test_apply_install_language_writes_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({"ui": {"locale": "auto"}, "k": 1}), encoding="utf-8")
            self.assertTrue(self.inst.apply_install_language(root, "ru-RU"))
            data = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(data["ui"]["locale"], "ru-RU")
            self.assertEqual(data["k"], 1)
            self.assertFalse(self.inst.apply_install_language(root / "nope", "en-US"))

    def test_shortcuts_localized(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            made = []
            calls = []

            def fake_make(lnk, target, workdir, description, icon=""):
                calls.append((Path(lnk), description))
                made.append(Path(lnk))
                return True

            env = {"USERPROFILE": str(tmp / "user"), "APPDATA": str(tmp / "appdata")}
            self.inst.set_language("ru-RU")
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(self.inst, "_make_shortcut", side_effect=fake_make):
                self.inst.create_shortcuts(tmp / "install", make_desktop=True)
            names = [p.name for p in made]
            self.assertIn("AmikaNG Восстановление и обновление среды.lnk", names)
            self.assertTrue(all("локальный ИИ-помощник" in desc for _p, desc in calls))

    def test_done_message_switches_language(self):
        self.inst.set_language("en-US")
        self.assertIn("installation complete", self.inst.tr("done_all", app="AmikaNG", version="0.0"))
        self.inst.set_language("ru-RU")
        self.assertIn("завершена", self.inst.tr("done_all", app="AmikaNG", version="0.0"))


class SettingsUiL18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from amika_ng import settings_ui
        cls.su = settings_ui

    def test_ui_text_maps_complete(self):
        maps = {}
        for code in SUPPORTED_LOCALES:
            data = json.loads((locale_dir() / f"{code}.json").read_text(encoding="utf-8"))
            self.assertIsInstance(data.get("ui_text"), dict, code)
            maps[code] = data["ui_text"]
        base = maps["zh-CN"]
        self.assertGreater(len(base), 150)
        for code in ("en-US", "ru-RU"):
            self.assertEqual(set(maps[code]), set(base), code)
            for src, val in base.items():
                self.assertEqual(_fields(maps[code][src]), _fields(src), f"{code}:{src}")
        for probe in ("AI 接口", "本地模型", "环境自检", "常规", "保存设置", "登录此微软帐号",
                      "下载所选模型", "一键修复并补齐环境（自动安装缺失组件）", "界面语言"):
            self.assertIn(probe, base)

    def test_t_text_translation(self):
        self.assertEqual(self.su.t_text("保存设置", "zh-CN"), "保存设置")
        self.assertEqual(self.su.t_text("保存设置", "en-US"), "Save Settings")
        self.assertEqual(self.su.t_text("保存设置", "ru-RU"), "Сохранить настройки")
        self.assertEqual(self.su.t_text("保存设置"), "保存设置")      # 单测默认中文
        msg = self.su.t_text("配置文件：{path}", "en-US", path="C:/x")
        self.assertEqual(msg, "Config file: C:/x")
        self.assertEqual(self.su.t_text("不存在的键", "en-US"), "不存在的键")

    def test_copilot_helpers_localized_and_default_chinese(self):
        opts_zh = self.su._copilot_model_options()
        self.assertIn("任务的最佳模型", opts_zh[0][0])
        opts_en = self.su._copilot_model_options("en-US")
        self.assertIn("best model", opts_en[0][0])
        self.assertIn("uses credits", opts_en[3][0])
        opts_ru = self.su._copilot_model_options("ru-RU")
        self.assertIn("расходует баллы", opts_ru[3][0])
        self.assertIn("канал tone=", self.su.copilot_model_summary("claude-opus-5.5", "ru-RU"))
        self.assertIn("通道 tone=", self.su.copilot_model_summary("claude-opus-5.5"))

    def test_language_options_localized(self):
        from amika_ng.interpret.languages import language_choices
        zh = language_choices(include_auto=True)
        en = language_choices(include_auto=True, locale="en-US")
        ru = language_choices(include_auto=True, locale="ru-RU")
        self.assertEqual(zh[0], ("auto", "自动检测（auto）"))
        self.assertEqual(en[0], ("auto", "Auto detect (auto)"))
        self.assertEqual(ru[0], ("auto", "Автоопределение (auto)"))
        self.assertEqual(len(zh), len(en))
        self.assertEqual(len(zh), len(ru))
        self.assertTrue(any("English (en-US)" == label for _v, label in en))
        self.assertTrue(any(label.startswith("Русский") for _v, label in ru))

    def test_recommend_reason_has_localization_key(self):
        from amika_ng import catalog
        rec = catalog.recommend_model(None)
        self.assertIn(rec["reason_key"], ("gpu", "gpu_small", "cpu", "low"))
        templates = {
            "gpu": "独显 {gpu}（{vram} GB 显存）+ {ram} GB 内存 + {threads} 线程",
            "gpu_small": "独显 {gpu}（{vram} GB 显存）放不下更大模型，选 {params} 轻量型号（{threads} 线程 / {ram} GB 内存）",
            "cpu": "无可用独显，纯 CPU（{threads} 线程 / {ram} GB 内存）",
            "low": "配置较低（{threads} 线程 / {ram} GB 内存），先用最小模型兜底",
        }
        src = templates[rec["reason_key"]]
        data = json.loads((locale_dir() / "en-US.json").read_text(encoding="utf-8"))
        self.assertIn(src, data["ui_text"])


if __name__ == "__main__":
    unittest.main()