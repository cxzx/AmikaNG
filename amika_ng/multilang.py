"""Amika 多语言文本引擎（0.21.0）：纯 Python 标准库，不依赖任何第三方库。

面向非图片文本（纯文本/文档/聊天/命令行/剪贴板/论文/商业文案）的多语言支持：
  * detect_language(text)      — 识别 25+ 常用语言（中/英/俄/乌克兰/日/韩/阿拉伯/波斯/希伯来/印地/泰/
                                  法/德/西/葡/意/土/越/波兰/荷兰/印尼/马来/哈萨克/希腊/瑞典/捷克）
  * detect_scripts(text)       — 识别文本使用的书写系统（汉字/假名/谚文/西里尔/阿拉伯/希伯来/天城文/泰文/拉丁）
  * split_sentences(text)      — 多语言分句（支持 . ! ? 。！？ ؟ ؛ 等标点，避免小数/缩写误切）
  * tokenize(text)             — 多语言分词（拉丁/西里尔等按词，CJK 按字/连续日文；保留标点）
  * normalize_text(text)       — Unicode NFC 规范化 + 空白整理 + 可选大小写折叠
  * language_reply(...)        — 多语言模板回复（供 Lite 内核/离线兜底按用户语言回复）
  * language_prompt(text)      — 生成“请用用户语言回复”的系统提示（供模型/Agent 使用）

任何 Unicode 文本都按字节/字符安全处理，不会因为非中文/非英文/非 UTF-8 字符报错。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

# ---------------------------------------------------------------------------- 书写系统
_SCRIPT_TESTS = [
    ("Han", lambda ch: "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf" or "\u20000" <= ch <= "\u2a6df"),
    ("Hiragana", lambda ch: "\u3040" <= ch <= "\u309f"),
    ("Katakana", lambda ch: "\u30a0" <= ch <= "\u30ff" or "\u31f0" <= ch <= "\u31ff"),
    ("Hangul", lambda ch: "\uac00" <= ch <= "\ud7af" or "\u1100" <= ch <= "\u11ff" or "\u3130" <= ch <= "\u318f"),
    ("Cyrillic", lambda ch: "\u0400" <= ch <= "\u04ff" or "\u0500" <= ch <= "\u052f"),
    ("Arabic", lambda ch: "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f" or "\u08a0" <= ch <= "\u08ff"),
    ("Hebrew", lambda ch: "\u0590" <= ch <= "\u05ff"),
    ("Devanagari", lambda ch: "\u0900" <= ch <= "\u097f"),
    ("Thai", lambda ch: "\u0e00" <= ch <= "\u0e7f"),
    ("Greek", lambda ch: "\u0370" <= ch <= "\u03ff"),
    ("Armenian", lambda ch: "\u0530" <= ch <= "\u058f"),
    ("Georgian", lambda ch: "\u10a0" <= ch <= "\u10ff"),
    ("Tamil", lambda ch: "\u0b80" <= ch <= "\u0bff"),
    ("Bengali", lambda ch: "\u0980" <= ch <= "\u09ff"),
    ("Latin", lambda ch: ("a" <= ch.lower() <= "z") or "\u00c0" <= ch <= "\u024f" or "\u1e00" <= ch <= "\u1eff"),
]

LANGUAGE_NAMES = {
    "zh": "中文", "en": "English", "ru": "Русский", "uk": "Українська", "ja": "日本語", "ko": "한국어",
    "ar": "العربية", "fa": "فارسی", "he": "עברית", "hi": "हिन्दी", "bn": "বাংলা", "th": "ไทย",
    "fr": "Français", "de": "Deutsch", "es": "Español", "pt": "Português", "it": "Italiano",
    "tr": "Türkçe", "vi": "Tiếng Việt", "pl": "Polski", "nl": "Nederlands", "id": "Bahasa Indonesia",
    "ms": "Bahasa Melayu", "kk": "Қазақша", "el": "Ελληνικά", "sv": "Svenska", "cs": "Čeština",
    "ro": "Română", "hu": "Magyar", "fi": "Suomi", "unknown": "未知",
}

_LATIN_HINTS: dict[str, list[str]] = {
    "en": ["the", "and", "you", "this", "that", "with", "hello", "please", "thanks", "what", "how", "is", "are",
           "of", "to", "in", "for", "not", "have", "can", "will", "good", "morning"],
    "fr": ["le", "la", "les", "des", "est", "et", "vous", "nous", "bonjour", "merci", "avec", "pour", "dans",
           "une", "un", "du", "ce", "que", "qui", "pas", "sur", "salut", "au revoir"],
    "de": ["der", "die", "das", "und", "ist", "nicht", "ich", "du", "sie", "mit", "für", "auf", "ein", "eine",
           "hallo", "danke", "bitte", "wie", "was", "guten", "tag", "auch", "von", "zu", "den"],
    "es": ["el", "la", "los", "las", "que", "es", "y", "de", "en", "un", "una", "por", "para", "con", "hola",
           "gracias", "por favor", "cómo", "como", "buenos", "días", "está", "no", "sí"],
    "pt": ["o", "a", "os", "as", "que", "é", "e", "de", "em", "um", "uma", "para", "com", "olá", "obrigado",
           "obrigada", "por favor", "como", "está", "não", "bom", "dia"],
    "it": ["il", "lo", "la", "gli", "le", "che", "è", "e", "di", "un", "una", "per", "con", "ciao", "grazie",
           "come", "stai", "buongiorno", "non", "sì", "prego"],
    "tr": ["ve", "bir", "bu", "şu", "için", "ile", "de", "da", "ne", "nasıl", "merhaba", "teşekkür", "teşekkürler",
           "evet", "hayır", "iyi", "günler", "ben", "sen", "var", "yok"],
    "vi": ["và", "là", "của", "có", "không", "tôi", "bạn", "xin", "chào", "cảm", "ơn", "một", "những", "được",
           "người", "này", "cho", "với"],
    "pl": ["i", "w", "na", "nie", "to", "jest", "że", "się", "z", "do", "jak", "dzień", "dobry", "dziękuję",
           "proszę", "cześć", "tak", "co"],
    "nl": ["de", "het", "een", "en", "van", "ik", "je", "niet", "dat", "is", "met", "voor", "op", "hallo",
           "dank", "bedankt", "graag", "hoe", "gaat", "goedemorgen"],
    "id": ["dan", "yang", "di", "ke", "dari", "ini", "itu", "dengan", "untuk", "tidak", "saya", "anda",
           "halo", "terima", "kasih", "selamat", "pagi", "apa", "kabar"],
    "ms": ["dan", "yang", "di", "ke", "dari", "ini", "itu", "dengan", "untuk", "tidak", "saya", "anda",
           "helo", "terima", "kasih", "selamat", "pagi", "apa", "khabar"],
    "sv": ["och", "att", "det", "som", "en", "på", "är", "av", "för", "med", "till", "inte", "jag", "du",
           "hej", "tack", "hur", "mår", "god", "morgon"],
    "cs": ["a", "se", "na", "je", "že", "to", "v", "z", "do", "k", "jak", "dobrý", "den", "děkuji",
           "prosím", "ahoj", "ano", "ne"],
    "ro": ["și", "în", "de", "la", "cu", "pe", "nu", "este", "un", "o", "că", "pentru", "bună", "mulțumesc",
           "te", "rog", "ce", "fac"],
    "hu": ["és", "a", "az", "hogy", "nem", "is", "egy", "van", "van", "jó", "napot", "köszönöm", "kérem",
           "szia", "hogy", "vagy"],
    "fi": ["ja", "on", "ei", "se", "että", "minä", "sinä", "kiitos", "hyvää", "päivää", "hei", "mitä", "kuuluu"],
}


def _script_of(ch: str) -> Optional[str]:
    for name, test in _SCRIPT_TESTS:
        try:
            if test(ch):
                return name
        except Exception:
            continue
    return None


def detect_scripts(text: str) -> dict:
    """统计文本中各书写系统字符数（忽略空白/数字/标点）。"""
    counts: dict[str, int] = {}
    for ch in str(text or ""):
        if ch.isspace() or ch.isdigit() or unicodedata.category(ch).startswith(("P", "S")):
            continue
        sc = _script_of(ch)
        if sc:
            counts[sc] = counts.get(sc, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _has_any(text: str, chars: str) -> bool:
    return any(ch in text for ch in chars)


def detect_language(text: str, default: str = "en") -> str:
    """启发式多语言识别，返回 ISO 639-1 语言代码。"""
    s = str(text or "").strip()
    if not s:
        return "unknown"
    scripts = detect_scripts(s)
    if not scripts:
        # 纯数字/符号/emoji
        if any("\u4e00" <= ch <= "\u9fff" for ch in s):
            return "zh"
        return default
    top = next(iter(scripts))
    if top in ("Hiragana", "Katakana"):
        return "ja"
    if top == "Han":
        # 汉字为主：有假名则日文；否则中文
        if scripts.get("Hiragana", 0) + scripts.get("Katakana", 0) > 0:
            return "ja"
        return "zh"
    if top == "Hangul":
        return "ko"
    if top == "Cyrillic":
        low = s.lower()
        if _has_any(low, "әғқңөұүһ") or ("қ" in low and "ұ" in low):
            return "kk"
        # 乌克兰语特征字母
        if _has_any(low, "їєґі") and not _has_any(low, "ыэъё"):
            return "uk"
        # 保加利亚/塞尔维亚等西里尔次要区分：默认俄语
        return "ru"
    if top == "Arabic":
        if _has_any(s, "پچژگک") or "ی" in s:
            return "fa"
        return "ar"
    if top == "Hebrew":
        return "he"
    if top in ("Devanagari",):
        return "hi"
    if top == "Bengali":
        return "bn"
    if top == "Thai":
        return "th"
    if top == "Greek":
        return "el"
    if top in ("Armenian",):
        return "hy" if False else "unknown"
    if top in ("Georgian",):
        return "ka" if False else "unknown"
    if top in ("Tamil",):
        return "ta" if False else "unknown"
    if top == "Latin":
        # 越南语声调字符
        if _has_any(s, "ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"):
            return "vi"
        low = " " + re.sub(r"[^\w\s]", " ", s.lower()) + " "
        words = set(low.split())
        best, best_score = default, 0
        for lang, hints in _LATIN_HINTS.items():
            score = 0
            for h in hints:
                if " " in h:
                    if h in low:
                        score += 2
                elif h in words:
                    score += 1
            if score > best_score:
                best, best_score = lang, score
        if best_score > 0:
            return best
        return default
    return default


def language_name(lang: str) -> str:
    return LANGUAGE_NAMES.get(str(lang or "").lower(), str(lang or "Unknown"))


def normalize_text(text: str, *, nfc: bool = True, collapse_space: bool = True, lower: bool = False) -> str:
    """Unicode 安全规范化：NFC + 统一空白，保留所有语言字符与换行结构。"""
    s = str(text or "")
    if nfc:
        s = unicodedata.normalize("NFC", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if collapse_space:
        s = re.sub(r"[ \t\u00a0\u3000]+", " ", s)
        s = "\n".join(line.strip() for line in s.split("\n"))
        s = re.sub(r"\n{3,}", "\n\n", s)
    if lower:
        s = s.lower()
    return s.strip()


# ---------------------------------------------------------------------------- 分句 / 分词
_ABBREV = {"mr", "mrs", "ms", "dr", "prof", "etc", "e.g", "i.e", "vs", "no", "fig", "st", "г", "ул", "д", "т",
           "им", "проф", "mr.", "dr.", "г.", "т.д", "т.п"}


def split_sentences(text: str, lang: str = "auto") -> list[str]:
    """多语言分句：支持拉丁/西里尔句点问叹、CJK 标点、阿拉伯问号/分号。"""
    s = normalize_text(text, collapse_space=False)
    if not s:
        return []
    if lang in ("auto", None):
        lang = detect_language(s)
    out: list[str] = []
    # 逐字符扫描，避免小数点和缩写误切
    buf: list[str] = []
    i = 0
    n = len(s)
    enders = ".!?。！？؟؛;…\n"
    cjk_enders = "。！？؛…"
    while i < n:
        ch = s[i]
        buf.append(ch)
        if ch in enders:
            if ch == ".":
                prev = s[max(0, i - 4):i].lower()
                # 小数点：前有数字且后有数字
                if i > 0 and i + 1 < n and s[i - 1].isdigit() and s[i + 1].isdigit():
                    i += 1; continue
                # 缩写
                token = re.search(r"([A-Za-zА-Яа-яЁё.]+)$", "".join(buf[:-1]))
                if token and token.group(1).lower().rstrip(".") in _ABBREV:
                    i += 1; continue
                # 单字母缩写（如 A. B.）
                if prev.strip().lower() in _ABBREV:
                    i += 1; continue
            # 连续结束符并入当前句
            j = i + 1
            while j < n and s[j] in enders and s[j] != "\n":
                buf.append(s[j]); j += 1
            # 结束符后引号/括号并入
            while j < n and s[j] in "”’\"'»)]}」』）":
                buf.append(s[j]); j += 1
            seg = "".join(buf).strip()
            if seg:
                out.append(seg)
            buf = []
            i = j
            continue
        # 段落换行也断句（但单换行先保留）
        if ch == "\n" and buf and "".join(buf).strip():
            # 下一行若明显新段则断句；简单按连续两个换行断
            if i + 1 < n and s[i + 1] == "\n":
                seg = "".join(buf).strip()
                if seg:
                    out.append(seg)
                buf = []
        i += 1
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return [x for x in out if x.strip()]


_TOKEN_RE = re.compile(
    r"[A-Za-zÀ-ÖØ-öø-ÿА-Яа-яЁё\u0400-\u04FF\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\u0900-\u097F\u0E00-\u0E7F]+"
    r"(?:['’\-][A-Za-zÀ-ÖØ-öø-ÿА-Яа-яЁё\u0400-\u04FF]+)*"
    r"|\d+(?:[.,]\d+)*"
    r"|[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af]"
    r"|[^\s]"
)


def tokenize(text: str, lang: str = "auto") -> list[str]:
    """轻量多语言分词：拉丁/西里尔按词，CJK/日文/韩文按字，保留数字/标点。"""
    s = normalize_text(text, collapse_space=False)
    if not s:
        return []
    return _TOKEN_RE.findall(s)


def tokenize_with_offsets(text: str) -> list[dict]:
    s = str(text or "")
    return [{"token": m.group(0), "start": m.start(), "end": m.end()} for m in _TOKEN_RE.finditer(s)]


def text_stats(text: str) -> dict:
    s = str(text or "")
    lang = detect_language(s)
    scripts = detect_scripts(s)
    sentences = split_sentences(s, lang)
    tokens = tokenize(s, lang)
    words = [t for t in tokens if any(ch.isalnum() for ch in t)]
    return {
        "language": lang, "language_name": language_name(lang), "scripts": scripts,
        "chars": len(s), "chars_no_space": len(re.sub(r"\s", "", s)),
        "words": len(words), "tokens": len(tokens), "sentences": len(sentences), "lines": len(s.splitlines()),
        "is_rtl": lang in ("ar", "fa", "he"),
        "normalized": normalize_text(s),
    }


# ---------------------------------------------------------------------------- 多语言回复模板
_REPLY_TEMPLATES = {
    "zh": {
        "lite_intro": "我是 Amika 自研超模型（Lite 零依赖后备内核），已经内置在 AmikaNG 里，不依赖其它本地大模型；当前设备以纯 Python 模式运行。",
        "calc": "计算结果是 {r}。",
        "digit": "我是 Amika 自研超模型（Lite 零依赖后备内核），目前这台设备未启用 NumPy 神经核；基础算术可以帮你算，复杂推理建议启用 NumPy 档位。",
        "hello": "你好！我是 Amika，很高兴为你服务。",
        "ack": "收到，我会用中文继续帮你。",
    },
    "en": {
        "lite_intro": "I am Amika Super (Lite zero-dependency fallback engine), built into AmikaNG with no dependency on other local LLMs; running in pure Python mode on this device.",
        "calc": "The result is {r}.",
        "digit": "I am Amika Super (Lite fallback). NumPy neural mode is not enabled on this device; I can still do basic arithmetic. Enable the NumPy tier for deeper reasoning.",
        "hello": "Hello! I am Amika. How can I help you?",
        "ack": "Got it — I'll continue in English.",
    },
    "ru": {
        "lite_intro": "Я Amika Super (облегчённое ядро без зависимостей), встроенное в AmikaNG; другие локальные LLM не требуются, сейчас работает режим чистого Python.",
        "calc": "Результат: {r}.",
        "digit": "Я Amika Super (Lite). Нейроядро NumPy на этом устройстве не включено; базовую арифметику могу посчитать. Для сложных задач включите уровень NumPy.",
        "hello": "Привет! Я Amika. Чем могу помочь?",
        "ack": "Понял, продолжаю на русском.",
    },
    "ja": {
        "lite_intro": "私は Amika Super（Lite ゼロ依存フォールバックエンジン）です。AmikaNG に内蔵され、他のローカル LLM に依存せず、現在は純 Python モードで動作しています。",
        "calc": "計算結果は {r} です。",
        "digit": "Amika Super（Lite）です。この端末では NumPy ニューラルモードが無効ですが、基本的な計算はできます。",
        "hello": "こんにちは！Amika です。どのようにお手伝いできますか？",
        "ack": "わかりました。日本語で続けます。",
    },
    "ko": {
        "lite_intro": "저는 Amika Super(Lite 무의존 폴백 엔진)입니다. AmikaNG에 내장되어 있으며 다른 로컬 LLM 없이 순수 Python 모드로 실행 중입니다.",
        "calc": "계산 결과는 {r}입니다.",
        "digit": "Amika Super(Lite)입니다. 이 기기에서는 NumPy 신경 모드가 비활성화되어 있지만 기본 계산은 가능합니다.",
        "hello": "안녕하세요! Amika입니다. 무엇을 도와드릴까요?",
        "ack": "알겠습니다. 한국어로 계속하겠습니다.",
    },
    "ar": {
        "lite_intro": "أنا Amika Super (محرك Lite الاحتياطي بدون تبعيات)، مدمج في AmikaNG دون الاعتماد على نماذج لغوية محلية أخرى؛ أعمل حالياً بوضع Python النقي.",
        "calc": "النتيجة هي {r}.",
        "digit": "أنا Amika Super (Lite). وضع NumPy العصبي غير مفعّل على هذا الجهاز؛ يمكنني إجراء العمليات الحسابية الأساسية.",
        "hello": "مرحباً! أنا Amika. كيف يمكنني مساعدتك؟",
        "ack": "حسناً، سأكمل باللغة العربية.",
    },
    "hi": {
        "lite_intro": "मैं Amika Super (Lite शून्य-निर्भरता बैकअप इंजन) हूँ, AmikaNG में अंतर्निहित; किसी अन्य स्थानीय LLM पर निर्भर नहीं, वर्तमान में शुद्ध Python मोड में चल रहा हूँ।",
        "calc": "परिणाम {r} है।",
        "digit": "मैं Amika Super (Lite) हूँ। इस डिवाइस पर NumPy न्यूरल मोड सक्रिय नहीं है; बुनियादी गणना कर सकता हूँ।",
        "hello": "नमस्ते! मैं Amika हूँ। मैं आपकी कैसे मदद कर सकता हूँ?",
        "ack": "ठीक है, मैं हिंदी में जारी रखूँगा।",
    },
    "he": {
        "lite_intro": "אני Amika Super (מנוע Lite ללא תלויות), מובנה ב-AmikaNG ללא תלות במודלים מקומיים אחרים; פועל כרגע במצב Python טהור.",
        "calc": "התוצאה היא {r}.",
        "digit": "אני Amika Super (Lite). מצב NumPy מושבת במכשיר זה; אני יכול לבצע חישובים בסיסיים.",
        "hello": "שלום! אני Amika. איך אפשר לעזור?",
        "ack": "בסדר, אמשיך בעברית.",
    },
    "fr": {
        "lite_intro": "Je suis Amika Super (moteur Lite sans dépendances), intégré à AmikaNG sans dépendre d'autres LLM locaux ; je fonctionne en mode Python pur.",
        "calc": "Le résultat est {r}.", "digit": "Je suis Amika Super (Lite) ; le mode NumPy est désactivé, mais je peux faire des calculs de base.",
        "hello": "Bonjour ! Je suis Amika. Comment puis-je vous aider ?", "ack": "Très bien, je continue en français.",
    },
    "de": {
        "lite_intro": "Ich bin Amika Super (Lite-Fallback ohne Abhängigkeiten), in AmikaNG integriert und ohne andere lokale LLMs; aktuell im reinen Python-Modus.",
        "calc": "Das Ergebnis ist {r}.", "digit": "Ich bin Amika Super (Lite); der NumPy-Modus ist deaktiviert, aber einfache Berechnungen sind möglich.",
        "hello": "Hallo! Ich bin Amika. Wie kann ich helfen?", "ack": "Alles klar, ich mache auf Deutsch weiter.",
    },
    "es": {
        "lite_intro": "Soy Amika Super (motor Lite sin dependencias), integrado en AmikaNG sin depender de otros LLM locales; funciono en modo Python puro.",
        "calc": "El resultado es {r}.", "digit": "Soy Amika Super (Lite); el modo NumPy está desactivado, pero puedo hacer cálculos básicos.",
        "hello": "¡Hola! Soy Amika. ¿En qué puedo ayudarte?", "ack": "Entendido, seguiré en español.",
    },
    "pt": {
        "lite_intro": "Sou o Amika Super (motor Lite sem dependências), integrado ao AmikaNG sem depender de outros LLMs locais; funciono em modo Python puro.",
        "calc": "O resultado é {r}.", "digit": "Sou o Amika Super (Lite); o modo NumPy está desativado, mas posso fazer cálculos básicos.",
        "hello": "Olá! Sou o Amika. Como posso ajudar?", "ack": "Certo, continuarei em português.",
    },
    "it": {
        "lite_intro": "Sono Amika Super (motore Lite senza dipendenze), integrato in AmikaNG senza altri LLM locali; funziono in modalità Python puro.",
        "calc": "Il risultato è {r}.", "digit": "Sono Amika Super (Lite); la modalità NumPy è disattivata, ma posso fare calcoli di base.",
        "hello": "Ciao! Sono Amika. Come posso aiutarti?", "ack": "Va bene, continuo in italiano.",
    },
}
_FALLBACK_EN = _REPLY_TEMPLATES["en"]
_HELLO_WORDS = {
    "zh": ["你好", "您好", "嗨", "哈喽", "早上好", "晚上好", "在吗"],
    "en": ["hello", "hi", "hey", "good morning", "good evening", "how are you"],
    "ru": ["привет", "здравствуйте", "доброе утро", "добрый день", "добрый вечер", "как дела"],
    "ja": ["こんにちは", "おはよう", "こんばんは", "はじめまして"],
    "ko": ["안녕", "안녕하세요", "반가워"],
    "ar": ["مرحبا", "أهلا", "السلام عليكم", "صباح الخير"],
    "hi": ["नमस्ते", "हैलो", "सुप्रभात"],
    "he": ["שלום", "היי", "בוקר טוב"],
    "fr": ["bonjour", "salut", "bonsoir"],
    "de": ["hallo", "guten tag", "guten morgen", "servus"],
    "es": ["hola", "buenos días", "buenas tardes"],
    "pt": ["olá", "oi", "bom dia", "boa tarde"],
    "it": ["ciao", "buongiorno", "salve"],
}


def is_greeting(text: str, lang: Optional[str] = None) -> bool:
    s = normalize_text(text, lower=True)
    lang = lang or detect_language(text)
    words = _HELLO_WORDS.get(lang, _HELLO_WORDS["en"]) + _HELLO_WORDS["en"] + _HELLO_WORDS["ru"]
    return any(w in s for w in words)


def template_reply(lang: str, key: str, **fmt) -> str:
    table = _REPLY_TEMPLATES.get(lang) or _FALLBACK_EN
    tpl = table.get(key) or _FALLBACK_EN.get(key) or ""
    try:
        return tpl.format(**fmt) if fmt else tpl
    except Exception:
        return tpl


def language_reply(user_text: str, kind: str = "lite_intro", **fmt) -> str:
    """按用户文本语言生成对应语言模板回复（kind: lite_intro/calc/digit/hello/ack）。"""
    lang = detect_language(user_text)
    if lang == "unknown":
        lang = "zh" if any("\u4e00" <= ch <= "\u9fff" for ch in str(user_text or "")) else "en"
    if kind == "auto":
        if is_greeting(user_text, lang):
            kind = "hello"
        else:
            kind = "lite_intro"
    return template_reply(lang, kind, **fmt)


def language_prompt(user_text: str) -> str:
    """生成多语言回复指令，追加到系统提示词中。"""
    lang = detect_language(user_text)
    if lang == "unknown":
        return ""
    return (f"The user is writing in {language_name(lang)} ({lang}). "
            f"Reply in {language_name(lang)} by default, unless the user explicitly asks for another language. "
            "Preserve names, numbers, code and quotes accurately; use UTF-8 text.")


def format_stats(text: str) -> str:
    st = text_stats(text)
    lines = [f"语言: {st['language_name']} ({st['language']})  书写系统: {', '.join(f'{k}×{v}' for k, v in st['scripts'].items()) or '无'}",
             f"字符: {st['chars']}（不含空白 {st['chars_no_space']}） 词/字: {st['words']}  分句: {st['sentences']}  行: {st['lines']}"]
    if st["is_rtl"]:
        lines.append("方向: 从右到左 (RTL)")
    return "\n".join(lines)


@dataclass
class TextProfile:
    language: str
    language_name: str
    scripts: dict
    rtl: bool


def profile(text: str) -> TextProfile:
    lang = detect_language(text)
    return TextProfile(lang, language_name(lang), detect_scripts(text), lang in ("ar", "fa", "he"))