"""界面多语言（i18n）：locale 资源外置在 locales/<tag>.json，可随时增加语言而不改代码。

用法：
    from amika_ng.i18n import I18n
    i18n = I18n("auto")          # 跟随系统；或 "zh-CN" / "en-US" / "ru-RU"
    i18n.t("status.ready")
    i18n.set_locale("en-US")
"""
from __future__ import annotations
from . import selfwin

import json
import locale as _locale
import os
from pathlib import Path
from typing import Optional

DEFAULT_LOCALE = "zh-CN"
SUPPORTED_LOCALES = ("zh-CN", "en-US", "ru-RU")

LOCALE_NAMES = {
    "zh-CN": "简体中文",
    "en-US": "English",
    "ru-RU": "Русский",
}

# Windows LANGID 主语言 ID -> 我们的 locale 标签
_WIN_PRIMARY_LANG = {
    0x04: "zh-CN",
    0x09: "en-US",
    0x19: "ru-RU",
}

_BASE_LANG_MAP = {
    "zh": "zh-CN",
    "en": "en-US",
    "ru": "ru-RU",
}


def locale_dir() -> Path:
    return Path(__file__).resolve().parent / "locales"


def normalize_locale(tag: Optional[str]) -> Optional[str]:
    """把 'zh_CN' / 'ru' / 'en-US' 等写法归一化为受支持的 locale；无法识别返回 None。"""
    if not tag:
        return None
    text = str(tag).strip().replace("_", "-")
    if not text or text.lower() == "auto":
        return None
    low = text.lower()
    for item in SUPPORTED_LOCALES:
        if low == item.lower():
            return item
    base = low.split("-")[0]
    return _BASE_LANG_MAP.get(base)


def system_locale() -> str:
    """读取系统界面语言（Windows 用 GetUserDefaultUILanguage，其它平台用 locale）。"""
    if os.name == "nt":
        try:
            import ctypes
            langid = int(selfwin.d("kernel32").GetUserDefaultUILanguage())
            primary = langid & 0x3FF
            mapped = _WIN_PRIMARY_LANG.get(primary)
            if mapped:
                return mapped
        except Exception:
            pass
    try:
        tag, _enc = _locale.getlocale()
    except Exception:
        tag = None
    return normalize_locale(tag) or DEFAULT_LOCALE


def available_locales() -> list[dict]:
    return [{"code": code, "name": LOCALE_NAMES.get(code, code)} for code in SUPPORTED_LOCALES]


class I18n:
    """轻量翻译器：嵌套 JSON，点号取键，缺失时回退到默认语言，再回退到键名本身。"""

    def __init__(self, locale: Optional[str] = None, *, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory else locale_dir()
        self._cache: dict[str, dict] = {}
        self.locale = DEFAULT_LOCALE
        self.set_locale(locale or "auto")

    # ---------------------------------------------------------------- 加载
    def _load(self, code: str) -> dict:
        if code in self._cache:
            return self._cache[code]
        path = self.directory / f"{code}.json"
        data: dict = {}
        if path.is_file():
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:
                data = {}
        self._cache[code] = data
        return data

    def set_locale(self, locale: Optional[str]) -> str:
        if not locale or str(locale).lower() == "auto":
            resolved = system_locale()
        else:
            resolved = normalize_locale(locale) or DEFAULT_LOCALE
        if not (self.directory / f"{resolved}.json").is_file():
            resolved = DEFAULT_LOCALE
        self.locale = resolved
        self._load(resolved)
        return resolved

    # ---------------------------------------------------------------- 翻译
    @staticmethod
    def _lookup(data: dict, key: str):
        cur = data
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return None
        return cur

    def t(self, key: str, **kwargs) -> str:
        value = self._lookup(self._load(self.locale), key)
        if not isinstance(value, str):
            value = self._lookup(self._load(DEFAULT_LOCALE), key)
        if not isinstance(value, str):
            return key
        if kwargs:
            try:
                return value.format(**kwargs)
            except Exception:
                return value
        return value

    def __call__(self, key: str, **kwargs) -> str:
        return self.t(key, **kwargs)