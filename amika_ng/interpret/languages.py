"""同传语言注册表：whisper.cpp 支持的全部语种（100 个语言 / 方言）+ 常用 TTS 语音建议。

- 识别（ASR）：whisper.cpp 原生支持以下全部语言代码，`-l auto` 时自动检测语种；
- 翻译（LLM）：翻译提示词通过本表的英文名 / 中文名描述源语言和目标语言，不再局限于原来的 30 种；
- 语音播报（Piper TTS）：`PIPER_VOICES` 给出每种语言可用的 Piper 语音（按需下载）；
- 界面与命令行统一用 BCP-47 风格（zh-CN / en-US / ru-RU）或两字母代码（zh / en / ru）均可。
"""
from __future__ import annotations

from typing import Iterable, Optional

# code: (English name, 中文名, 本族语名称)
_RAW: dict[str, tuple[str, str, str]] = {
    "af": ("Afrikaans", "南非荷兰语", "Afrikaans"),
    "am": ("Amharic", "阿姆哈拉语", "አማርኛ"),
    "ar": ("Arabic", "阿拉伯语", "العربية"),
    "as": ("Assamese", "阿萨姆语", "অসমীয়া"),
    "az": ("Azerbaijani", "阿塞拜疆语", "Azərbaycanca"),
    "ba": ("Bashkir", "巴什基尔语", "Башҡортса"),
    "be": ("Belarusian", "白俄罗斯语", "Беларуская"),
    "bg": ("Bulgarian", "保加利亚语", "Български"),
    "bn": ("Bengali", "孟加拉语", "বাংলা"),
    "bo": ("Tibetan", "藏语", "བོད་སྐད"),
    "br": ("Breton", "布列塔尼语", "Brezhoneg"),
    "bs": ("Bosnian", "波斯尼亚语", "Bosanski"),
    "ca": ("Catalan", "加泰罗尼亚语", "Català"),
    "cs": ("Czech", "捷克语", "Čeština"),
    "cy": ("Welsh", "威尔士语", "Cymraeg"),
    "da": ("Danish", "丹麦语", "Dansk"),
    "de": ("German", "德语", "Deutsch"),
    "el": ("Greek", "希腊语", "Ελληνικά"),
    "en": ("English", "英语", "English"),
    "es": ("Spanish", "西班牙语", "Español"),
    "et": ("Estonian", "爱沙尼亚语", "Eesti"),
    "eu": ("Basque", "巴斯克语", "Euskara"),
    "fa": ("Persian", "波斯语", "فارسی"),
    "fi": ("Finnish", "芬兰语", "Suomi"),
    "fo": ("Faroese", "法罗语", "Føroyskt"),
    "fr": ("French", "法语", "Français"),
    "gl": ("Galician", "加利西亚语", "Galego"),
    "gu": ("Gujarati", "古吉拉特语", "ગુજરાતી"),
    "ha": ("Hausa", "豪萨语", "Hausa"),
    "haw": ("Hawaiian", "夏威夷语", "ʻŌlelo Hawaiʻi"),
    "he": ("Hebrew", "希伯来语", "עברית"),
    "hi": ("Hindi", "印地语", "हिन्दी"),
    "hr": ("Croatian", "克罗地亚语", "Hrvatski"),
    "ht": ("Haitian Creole", "海地克里奥尔语", "Kreyòl ayisyen"),
    "hu": ("Hungarian", "匈牙利语", "Magyar"),
    "hy": ("Armenian", "亚美尼亚语", "Հայերեն"),
    "id": ("Indonesian", "印度尼西亚语", "Bahasa Indonesia"),
    "is": ("Icelandic", "冰岛语", "Íslenska"),
    "it": ("Italian", "意大利语", "Italiano"),
    "ja": ("Japanese", "日语", "日本語"),
    "jv": ("Javanese", "爪哇语", "Basa Jawa"),
    "ka": ("Georgian", "格鲁吉亚语", "ქართული"),
    "kk": ("Kazakh", "哈萨克语", "Қазақша"),
    "km": ("Khmer", "高棉语", "ខ្មែរ"),
    "kn": ("Kannada", "卡纳达语", "ಕನ್ನಡ"),
    "ko": ("Korean", "韩语", "한국어"),
    "la": ("Latin", "拉丁语", "Latina"),
    "lb": ("Luxembourgish", "卢森堡语", "Lëtzebuergesch"),
    "ln": ("Lingala", "林加拉语", "Lingála"),
    "lo": ("Lao", "老挝语", "ລາວ"),
    "lt": ("Lithuanian", "立陶宛语", "Lietuvių"),
    "lv": ("Latvian", "拉脱维亚语", "Latviešu"),
    "mg": ("Malagasy", "马达加斯加语", "Malagasy"),
    "mi": ("Maori", "毛利语", "Māori"),
    "mk": ("Macedonian", "马其顿语", "Македонски"),
    "ml": ("Malayalam", "马拉雅拉姆语", "മലയാളം"),
    "mn": ("Mongolian", "蒙古语", "Монгол"),
    "mr": ("Marathi", "马拉地语", "मराठी"),
    "ms": ("Malay", "马来语", "Bahasa Melayu"),
    "mt": ("Maltese", "马耳他语", "Malti"),
    "my": ("Burmese", "缅甸语", "မြန်မာ"),
    "ne": ("Nepali", "尼泊尔语", "नेपाली"),
    "nl": ("Dutch", "荷兰语", "Nederlands"),
    "nn": ("Norwegian Nynorsk", "新挪威语", "Nynorsk"),
    "no": ("Norwegian", "挪威语", "Norsk"),
    "oc": ("Occitan", "奥克语", "Occitan"),
    "pa": ("Punjabi", "旁遮普语", "ਪੰਜਾਬੀ"),
    "pl": ("Polish", "波兰语", "Polski"),
    "ps": ("Pashto", "普什图语", "پښتو"),
    "pt": ("Portuguese", "葡萄牙语", "Português"),
    "ro": ("Romanian", "罗马尼亚语", "Română"),
    "ru": ("Russian", "俄语", "Русский"),
    "sa": ("Sanskrit", "梵语", "संस्कृतम्"),
    "sd": ("Sindhi", "信德语", "سنڌي"),
    "si": ("Sinhala", "僧伽罗语", "සිංහල"),
    "sk": ("Slovak", "斯洛伐克语", "Slovenčina"),
    "sl": ("Slovenian", "斯洛文尼亚语", "Slovenščina"),
    "sn": ("Shona", "绍纳语", "ChiShona"),
    "so": ("Somali", "索马里语", "Soomaali"),
    "sq": ("Albanian", "阿尔巴尼亚语", "Shqip"),
    "sr": ("Serbian", "塞尔维亚语", "Српски"),
    "su": ("Sundanese", "巽他语", "Basa Sunda"),
    "sv": ("Swedish", "瑞典语", "Svenska"),
    "sw": ("Swahili", "斯瓦希里语", "Kiswahili"),
    "ta": ("Tamil", "泰米尔语", "தமிழ்"),
    "te": ("Telugu", "泰卢固语", "తెలుగు"),
    "tg": ("Tajik", "塔吉克语", "Тоҷикӣ"),
    "th": ("Thai", "泰语", "ไทย"),
    "tk": ("Turkmen", "土库曼语", "Türkmençe"),
    "tl": ("Tagalog", "他加禄语", "Tagalog"),
    "tr": ("Turkish", "土耳其语", "Türkçe"),
    "tt": ("Tatar", "鞑靼语", "Татарча"),
    "uk": ("Ukrainian", "乌克兰语", "Українська"),
    "ur": ("Urdu", "乌尔都语", "اردو"),
    "uz": ("Uzbek", "乌兹别克语", "Oʻzbekcha"),
    "vi": ("Vietnamese", "越南语", "Tiếng Việt"),
    "yi": ("Yiddish", "意第绪语", "ייִדיש"),
    "yo": ("Yoruba", "约鲁巴语", "Yorùbá"),
    "yue": ("Cantonese", "粤语", "粵語"),
    "zh": ("Chinese", "中文", "中文"),
}

# BCP-47 风格默认区域码
_BCP47 = {
    "zh": "zh-CN", "yue": "zh-HK", "en": "en-US", "ru": "ru-RU", "ja": "ja-JP",
    "ko": "ko-KR", "de": "de-DE", "fr": "fr-FR", "es": "es-ES", "it": "it-IT",
    "pt": "pt-BR", "ar": "ar-SA", "hi": "hi-IN", "tr": "tr-TR", "vi": "vi-VN",
    "id": "id-ID", "nl": "nl-NL", "pl": "pl-PL", "uk": "uk-UA", "cs": "cs-CZ",
    "sv": "sv-SE", "da": "da-DK", "fi": "fi-FI", "no": "nb-NO", "th": "th-TH",
    "he": "he-IL", "fa": "fa-IR", "el": "el-GR", "hu": "hu-HU", "ro": "ro-RO",
    "bg": "bg-BG", "sk": "sk-SK", "sl": "sl-SI", "hr": "hr-HR", "sr": "sr-RS",
    "ca": "ca-ES", "ms": "ms-MY", "tl": "fil-PH", "kk": "kk-KZ", "uz": "uz-UZ",
    "az": "az-AZ", "ta": "ta-IN", "te": "te-IN", "bn": "bn-BD", "ur": "ur-PK",
}

# 有 CJK 字符、按「字符」而非「词」来算 CER 的语言
CJK_LANGS = {"zh", "yue", "ja", "ko", "bo", "my", "th", "lo", "km", "mn"}

# Piper 语音建议：code -> {voice, path(相对 rhasspy/piper-voices 仓库), quality, url_base}
PIPER_VOICES: dict[str, dict] = {
    "zh": {"voice": "zh_CN-huayan-medium", "path": "zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx"},
    "en": {"voice": "en_US-amy-medium", "path": "en/en_US/amy/medium/en_US-amy-medium.onnx"},
    "ru": {"voice": "ru_RU-irina-medium", "path": "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx"},
    "de": {"voice": "de_DE-thorsten-medium", "path": "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx"},
    "fr": {"voice": "fr_FR-siwis-medium", "path": "fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx"},
    "es": {"voice": "es_ES-davefx-medium", "path": "es/es_ES/davefx/medium/es_ES-davefx-medium.onnx"},
    "it": {"voice": "it_IT-riccardo-x_low", "path": "it/it_IT/riccardo/x_low/it_IT-riccardo-x_low.onnx"},
    "pt": {"voice": "pt_BR-faber-medium", "path": "pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx"},
    "pl": {"voice": "pl_PL-darkman-medium", "path": "pl/pl_PL/darkman/medium/pl_PL-darkman-medium.onnx"},
    "uk": {"voice": "uk_UA-ukrainian_tts-medium", "path": "uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium.onnx"},
    "tr": {"voice": "tr_TR-dfki-medium", "path": "tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx"},
    "vi": {"voice": "vi_VN-vais1000-medium", "path": "vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx"},
    "nl": {"voice": "nl_NL-mls-medium", "path": "nl/nl_NL/mls/medium/nl_NL-mls-medium.onnx"},
    "cs": {"voice": "cs_CZ-jirka-medium", "path": "cs/cs_CZ/jirka/medium/cs_CZ-jirka-medium.onnx"},
    "ar": {"voice": "ar_JO-kareem-medium", "path": "ar/ar_JO/kareem/medium/ar_JO-kareem-medium.onnx"},
    "hi": {"voice": "hi_IN-pratham-medium", "path": "hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx"},
    "ja": {"voice": "ja_JP-kokoro-medium", "path": "ja/ja_JP/kokoro/medium/ja_JP-kokoro-medium.onnx"},
    "ko": {"voice": "ko_KR-kss-medium", "path": "ko/ko_KR/kss/medium/ko_KR-kss-medium.onnx"},
    "fa": {"voice": "fa_IR-amir-medium", "path": "fa/fa_IR/amir/medium/fa_IR-amir-medium.onnx"},
    "el": {"voice": "el_GR-rapunzelina-low", "path": "el/el_GR/rapunzelina/low/el_GR-rapunzelina-low.onnx"},
    "hu": {"voice": "hu_HU-anna-medium", "path": "hu/hu_HU/anna/medium/hu_HU-anna-medium.onnx"},
    "ro": {"voice": "ro_RO-mihai-medium", "path": "ro/ro_RO/mihai/medium/ro_RO-mihai-medium.onnx"},
    "sv": {"voice": "sv_SE-nst-medium", "path": "sv/sv_SE/nst/medium/sv_SE-nst-medium.onnx"},
    "da": {"voice": "da_DK-talesyntese-medium", "path": "da/da_DK/talesyntese/medium/da_DK-talesyntese-medium.onnx"},
    "no": {"voice": "no_NO-talesyntese-medium", "path": "no/no_NO/talesyntese/medium/no_NO-talesyntese-medium.onnx"},
    "fi": {"voice": "fi_FI-harri-medium", "path": "fi/fi_FI/harri/medium/fi_FI-harri-medium.onnx"},
    "bg": {"voice": "bg_BG-dimitar-medium", "path": "bg/bg_BG/dimitar/medium/bg_BG-dimitar-medium.onnx"},
    "kk": {"voice": "kk_KZ-iseke-x_low", "path": "kk/kk_KZ/iseke/x_low/kk_KZ-iseke-x_low.onnx"},
    "ka": {"voice": "ka_GE-natia-medium", "path": "ka/ka_GE/natia/medium/ka_GE-natia-medium.onnx"},
}
PIPER_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def normalize_lang(code: Optional[str]) -> str:
    """把 zh-CN / zh_CN / ZH 等归一化成两字母代码；auto / 空返回 ""。"""
    raw = str(code or "").strip().lower().replace("_", "-")
    if not raw or raw == "auto":
        return ""
    base = raw.split("-")[0]
    if base == "cmn" or base == "zh":
        return "zh"
    if base == "iw":
        return "he"
    if base == "in":
        return "id"
    if base == "nb" or base == "nn":
        return base
    return base if base in _RAW else base


def is_supported(code: Optional[str]) -> bool:
    base = normalize_lang(code)
    return base in _RAW


def to_bcp47(code: Optional[str]) -> str:
    base = normalize_lang(code)
    if not base:
        return "zh-CN"
    raw = str(code or "").strip().replace("_", "-")
    if "-" in raw and len(raw.split("-")[-1]) == 2:
        return raw
    return _BCP47.get(base, base)


def to_whisper_code(code: Optional[str]) -> str:
    """whisper-cli 的 -l 参数：两字母代码 / auto。"""
    base = normalize_lang(code)
    return base or "auto"


def language_info(code: Optional[str]) -> dict:
    base = normalize_lang(code)
    en, zh, native = _RAW.get(base, ("", "", ""))
    return {"code": base, "bcp47": to_bcp47(code) if base else "", "en": en, "zh": zh,
            "native": native, "tts": PIPER_VOICES.get(base, {}).get("voice", "")}


def language_display(code: Optional[str]) -> str:
    info = language_info(code)
    if not info["code"]:
        return "自动检测（auto）"
    label = f"{info['zh']} / {info['en']}"
    return f"{label}（{info['bcp47']}）" if info["bcp47"] != info["code"] else label


def language_choices(include_auto: bool = False, locale: Optional[str] = None) -> list[tuple[str, str]]:
    """给设置界面 / CLI 用的下拉列表：[(bcp47 或 auto, 显示名)]。

    locale 为 None 时保持原中文名排序；en / ru 时分别用英文名 / 本族语名称显示（仍附 BCP-47 代码）。
    """
    lang = str(locale or "").lower().replace("_", "-")
    if lang.startswith("en"):
        rows = [(to_bcp47(c), f"{en} ({to_bcp47(c)})") for c, (en, _zh, _n) in _RAW.items()]
        auto_label = "Auto detect (auto)"
        key_idx = 0
    elif lang.startswith("ru"):
        rows = [(to_bcp47(c), f"{native} ({to_bcp47(c)})") for c, (_en, _zh, native) in _RAW.items()]
        auto_label = "Автоопределение (auto)"
        key_idx = 2
    else:
        rows = [(to_bcp47(c), f"{zh}（{to_bcp47(c)}）") for c, (_en, zh, _n) in _RAW.items()]
        auto_label = "自动检测（auto）"
        key_idx = 1
    rows.sort(key=lambda r: r[1].casefold())
    if include_auto:
        rows.insert(0, ("auto", auto_label))
    return rows


def tts_voice_paths(voices_cfg: Optional[dict] = None) -> dict[str, str]:
    """把配置的 voices 映射成 by-base-code -> 路径，便于按语言查语音。"""
    out: dict[str, str] = {}
    for key, path in (voices_cfg or {}).items():
        base = normalize_lang(key)
        if base and path and base not in out:
            out[base] = str(path)
    return out


def tts_supported_languages(voices_cfg: Optional[dict] = None) -> list[str]:
    return sorted(set(tts_voice_paths(voices_cfg)) | set(PIPER_VOICES))


def describe_languages(codes: Optional[Iterable[str]] = None) -> str:
    rows = []
    for c in (codes if codes is not None else _RAW.keys()):
        info = language_info(c)
        rows.append(f"{info['bcp47']:<6} {info['zh']} / {info['en']} / {info['native']}")
    return "\n".join(rows)


__all__ = [
    "CJK_LANGS", "PIPER_VOICES", "PIPER_BASE_URL", "normalize_lang", "is_supported",
    "to_bcp47", "to_whisper_code", "language_info", "language_display", "language_choices",
    "tts_voice_paths", "tts_supported_languages", "describe_languages",
]