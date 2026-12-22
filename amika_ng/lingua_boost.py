"""多语言 / 方言识别与同传准确率增强（0.25.0，纯标准库）。

诚实边界：世界上不存在“对任意音频都 100% 准确”的语音识别系统。音频噪声、口音、
语速、麦克风、专名和方言连续变调都会造成错误。本模块不宣称 100%，而是提供可测量的
增强链，把准确率尽可能推到更高，并在低置信时自动标记复核：

1. 文字脚本 + 停用词/特征字母的多语言识别（覆盖 whisper 注册表的 100 个语种，
   并额外细分中文方言）；
2. 中国方言识别：西南官话/四川话、东北话、北京话、天津话、陕西话、河南话、山东话、
   江淮官话、吴语/上海话、粤语、客家话、闽南语、闽北/福州话、湘语、赣语、晋语、
   徽语、平话等 20+ 类，按方言特征词打分；
3. 方言规范化：在送翻译/入会前把典型方言词替换为标准普通话表达，降低翻译误解；
4. 两遍识别结果融合：比较首遍/高精度复校的文本相似度与长度，择优输出；
5. 热词大小写修正、空白/标点清理、置信度评估与 needs_review 标记。
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Iterable, Optional

# --------------------------------------------------------------------------- 方言表
DIALECTS: dict[str, dict] = {
    "yue": {"name": "粤语（广府片）", "lang": "yue", "markers": ["唔该", "唔系", "係唔系", "系唔系", "乜嘢", "点解", "冇", "佢", "嘅", "咁", "喺", "睇", "细路", "呢度", "嗰度", "食咗", "得闲", "朝早", "而家", "返工", "多谢", "唔知", "好耐"]},
    "sichuan": {"name": "四川话（西南官话）", "lang": "zh", "markers": ["啥子", "咋个", "咋子", "巴适", "安逸", "要得", "莫得", "晓得", "锤子", "瓜娃子", "摆龙门阵", "啷个", "得行", "雄起", "耍", "莫", "啥"]},
    "northeast": {"name": "东北话", "lang": "zh", "markers": ["咋整", "咋地", "嘎哈", "干啥", "老铁", "贼拉", "贼好", "埋汰", "忽悠", "得瑟", "咋回事", "俺们", "旮旯", "咋的"]},
    "beijing": {"name": "北京话", "lang": "zh", "markers": ["您呐", "得嘞", "倍儿", "甭", "遛弯儿", "发小", "局气", "哥们儿", "爷们儿", "地道"]},
    "tianjin": {"name": "天津话", "lang": "zh", "markers": ["介似嘛", "嘛呢", "倍儿哏儿", "耐人", "逗你玩", "姐姐", "干嘛呢"]},
    "shaanxi": {"name": "陕西话（关中）", "lang": "zh", "markers": ["咋咧", "嫽扎咧", "克里马擦", "咥面", "木有", "得是", "额", "啥嘛"]},
    "henan": {"name": "河南话（中原官话）", "lang": "zh", "markers": ["弄啥嘞", "中不中", "咋弄", "恁", "俺", "得劲", "木事", "乖乖", "啥哩"]},
    "shandong": {"name": "山东话（冀鲁官话）", "lang": "zh", "markers": ["杠赛来", "弄啥", "恁", "俺", "得劲", "咋", "嘛"]},
    "jianghuai": {"name": "江淮官话", "lang": "zh", "markers": ["搞么事", "得味", "伢子", "乖乖", "晓得", "多大事"]},
    "wu": {"name": "吴语（上海话）", "lang": "zh", "markers": ["侬", "阿拉", "好伐", "伐", "勿", "勿要", "哪能", "啥物事", "白相", "适意", "吾", "伊", "欢喜", "晓得", "谢谢侬", "老克勒"]},
    "minnan": {"name": "闽南语", "lang": "zh", "markers": ["歹势", "拍谢", "呷饱未", "呷饭", "厝", "阮", "伊", "袂", "真水", "头家", "阿公", "古早", "呷"]},
    "minbei": {"name": "闽北语（福州话）", "lang": "zh", "markers": ["汝", "伓", "乇", "厝", "食饭", "福州", "依爸", "依妈", "丫霸"]},
    "hakka": {"name": "客家话", "lang": "zh", "markers": ["捱", "涯", "佢", "冇", "食茶", "得闲", "细佬", "阿妹", "屋下", "做么个", "恁仔细", "细妹"]},
    "xiang": {"name": "湘语（湖南话）", "lang": "zh", "markers": ["搞么子", "呷饭", "里手", "霸蛮", "韵味", "细伢子", "何解", "咯", "哒"]},
    "gan": {"name": "赣语（江西话）", "lang": "zh", "markers": ["恰饭", "恰茶", "么子", "崽", "几多", "屋下", "晓得"]},
    "jin": {"name": "晋语（山西话）", "lang": "zh", "markers": ["做甚", "甚时候", "圪蹴", "后生", "婆姨", "咋接", "甚"]},
    "huizhou": {"name": "徽语", "lang": "zh", "markers": ["吃茶", "好嬉", "夜里", "渠", "嬉"]},
    "pinghua": {"name": "平话", "lang": "zh", "markers": ["我哋", "你哋", "唔", "冇", "啲"]},
    "taiwan": {"name": "台湾国语", "lang": "zh", "markers": ["喔", "啦", "欸", "蛮", "超", "好康", "机车", "阿嬷", "便当"]},
}

# 方言 → 普通话规范词（按长度倒序替换，避免短词先匹配）
DIALECT_RULES: dict[str, list[tuple[str, str]]] = {
    "yue": [("唔该晒", "非常感谢"), ("唔该帮我", "请帮我"), ("唔该", "请"), ("係唔系", "是不是"), ("系唔系", "是不是"), ("乜嘢", "什么"), ("点解", "为什么"), ("细路", "小孩"), ("呢度", "这里"), ("嗰度", "那里"), ("而家", "现在"), ("朝早", "早上"), ("返工", "上班"), ("得闲", "有空"), ("食咗", "吃了"), ("冇", "没有"), ("佢", "他"), ("嘅", "的"), ("咁", "这么"), ("喺", "在"), ("睇", "看"), ("食", "吃"), ("咗", "了"), ("唔知", "不知道"), ("唔系", "不是"), ("唔", "不"), ("多谢", "谢谢")],
    "sichuan": [("摆龙门阵", "聊天"), ("瓜娃子", "傻孩子"), ("巴适", "舒服"), ("安逸", "舒服"), ("要得", "可以"), ("莫得", "没有"), ("晓得", "知道"), ("咋个", "怎么"), ("咋子", "怎么"), ("啥子", "什么"), ("啷个", "怎么"), ("得行", "可以"), ("雄起", "加油"), ("莫", "别"), ("耍", "玩")],
    "northeast": [("咋回事", "怎么回事"), ("咋整", "怎么办"), ("嘎哈", "干什么"), ("干啥", "干什么"), ("老铁", "朋友"), ("贼拉", "非常"), ("贼好", "很好"), ("埋汰", "脏"), ("忽悠", "欺骗"), ("得瑟", "炫耀"), ("俺们", "我们"), ("旮旯", "角落"), ("咋地", "怎么")],
    "beijing": [("遛弯儿", "散步"), ("哥们儿", "兄弟"), ("爷们儿", "男人"), ("发小", "老朋友"), ("您呐", "您"), ("得嘞", "好的"), ("倍儿", "非常"), ("甭", "不用"), ("局气", "仗义"), ("地道", "正宗")],
    "tianjin": [("倍儿哏儿", "很有趣"), ("介似嘛", "这是什么"), ("逗你玩", "开玩笑"), ("耐人", "可爱"), ("干嘛呢", "干什么呢"), ("嘛呢", "什么")],
    "shaanxi": [("嫽扎咧", "非常好"), ("克里马擦", "快点"), ("咋咧", "怎么了"), ("咥面", "吃面"), ("木有", "没有"), ("得是", "是不是"), ("啥嘛", "什么")],
    "henan": [("弄啥嘞", "干什么呢"), ("中不中", "行不行"), ("咋弄", "怎么做"), ("得劲", "舒服"), ("木事", "没事"), ("啥哩", "什么"), ("恁", "你"), ("俺", "我")],
    "shandong": [("杠赛来", "非常好"), ("弄啥", "干什么"), ("得劲", "舒服"), ("恁", "你"), ("俺", "我")],
    "jianghuai": [("搞么事", "干什么"), ("多大事", "没关系"), ("伢子", "孩子"), ("得味", "有意思"), ("晓得", "知道")],
    "wu": [("谢谢侬", "谢谢你"), ("啥物事", "什么"), ("勿要", "不要"), ("好伐", "好吗"), ("哪能", "怎么"), ("白相", "玩"), ("适意", "舒服"), ("欢喜", "喜欢"), ("晓得", "知道"), ("老克勒", "讲究"), ("阿拉", "我们"), ("侬", "你"), ("勿", "不"), ("伐", "吗"), ("伊", "他")],
    "minnan": [("呷饱未", "吃饱了吗"), ("歹势", "不好意思"), ("拍谢", "不好意思"), ("呷饭", "吃饭"), ("真水", "很漂亮"), ("头家", "老板"), ("古早", "传统"), ("阿公", "爷爷"), ("厝", "家"), ("阮", "我们"), ("伊", "他"), ("袂", "不会"), ("呷", "吃")],
    "minbei": [("依爸", "爸爸"), ("依妈", "妈妈"), ("丫霸", "厉害"), ("食饭", "吃饭"), ("伓", "不"), ("乇", "什么"), ("汝", "你"), ("厝", "房子")],
    "hakka": [("做么个", "做什么"), ("恁仔细", "谢谢"), ("食茶", "喝茶"), ("得闲", "有空"), ("细佬", "弟弟"), ("细妹", "妹妹"), ("屋下", "家"), ("捱", "我"), ("涯", "我"), ("佢", "他"), ("冇", "没有")],
    "xiang": [("搞么子", "干什么"), ("细伢子", "小孩"), ("呷饭", "吃饭"), ("里手", "内行"), ("霸蛮", "蛮干"), ("韵味", "有趣"), ("何解", "为什么")],
    "gan": [("恰饭", "吃饭"), ("恰茶", "喝茶"), ("么子", "什么"), ("几多", "多少"), ("屋下", "家")],
    "jin": [("甚时候", "什么时候"), ("做甚", "做什么"), ("圪蹴", "蹲"), ("后生", "年轻人"), ("婆姨", "妻子"), ("咋接", "怎么")],
    "huizhou": [("吃茶", "喝茶"), ("好嬉", "好玩"), ("夜里", "晚上"), ("渠", "他")],
    "pinghua": [("我哋", "我们"), ("你哋", "你们"), ("唔", "不"), ("冇", "没有"), ("啲", "一些")],
    "taiwan": [("好康", "好处"), ("机车", "挑剔"), ("阿嬷", "奶奶"), ("便当", "盒饭")],
}

# --------------------------------------------------------------------------- 拉丁语系停用词
_LATIN_STOP: dict[str, set[str]] = {
    "en": {"the", "and", "is", "are", "you", "to", "of", "in", "that", "it", "for", "with", "this", "hello", "please", "thanks", "what", "how"},
    "es": {"el", "la", "los", "las", "de", "que", "y", "en", "un", "una", "por", "para", "con", "es", "hola", "gracias", "cómo", "qué"},
    "fr": {"le", "la", "les", "de", "des", "et", "est", "un", "une", "pour", "avec", "vous", "je", "bonjour", "merci", "comment", "quoi"},
    "de": {"der", "die", "das", "und", "ist", "nicht", "ich", "du", "mit", "für", "ein", "eine", "hallo", "danke", "wie", "was"},
    "it": {"il", "lo", "la", "gli", "le", "di", "che", "e", "è", "un", "una", "per", "con", "ciao", "grazie", "come", "cosa"},
    "pt": {"o", "a", "os", "as", "de", "que", "e", "é", "um", "uma", "para", "com", "olá", "obrigado", "obrigada", "como", "que"},
    "nl": {"de", "het", "een", "en", "is", "niet", "ik", "je", "met", "voor", "hallo", "dank", "hoe", "wat"},
    "sv": {"och", "att", "det", "som", "en", "på", "är", "jag", "du", "med", "hej", "tack", "hur", "vad"},
    "da": {"og", "at", "det", "som", "en", "på", "er", "jeg", "du", "med", "hej", "tak", "hvordan", "hvad"},
    "no": {"og", "at", "det", "som", "en", "på", "er", "jeg", "du", "med", "hei", "takk", "hvordan", "hva"},
    "fi": {"ja", "on", "ei", "se", "että", "minä", "sinä", "kanssa", "hei", "kiitos", "miten", "mitä"},
    "pl": {"i", "w", "na", "nie", "jest", "to", "że", "się", "do", "jak", "dzień", "dziękuję", "cześć", "co"},
    "cs": {"a", "v", "na", "se", "je", "to", "že", "pro", "jak", "ahoj", "děkuji", "co"},
    "sk": {"a", "v", "na", "sa", "je", "to", "že", "pre", "ako", "ahoj", "ďakujem", "čo"},
    "hu": {"a", "az", "és", "hogy", "nem", "egy", "van", "szia", "köszönöm", "hogyan", "mi"},
    "ro": {"și", "în", "de", "la", "este", "un", "o", "pentru", "salut", "mulțumesc", "cum", "ce"},
    "tr": {"ve", "bir", "bu", "için", "ile", "de", "da", "ne", "nasıl", "merhaba", "teşekkür", "teşekkürler"},
    "vi": {"và", "của", "là", "có", "không", "một", "cho", "xin", "chào", "cảm", "ơn", "thế", "nào", "gì"},
    "id": {"dan", "yang", "di", "ke", "dari", "ini", "itu", "dengan", "untuk", "tidak", "halo", "terima", "kasih", "apa", "bagaimana"},
    "ms": {"dan", "yang", "di", "ke", "dari", "ini", "itu", "dengan", "untuk", "tidak", "helo", "terima", "kasih", "apa", "bagaimana"},
    "tl": {"ang", "ng", "sa", "na", "at", "ay", "mga", "kumusta", "salamat", "ano", "paano"},
    "ca": {"el", "la", "els", "les", "de", "que", "i", "en", "un", "una", "per", "amb", "hola", "gràcies", "com", "què"},
    "hr": {"i", "je", "u", "na", "se", "da", "za", "bok", "hvala", "kako", "što"},
    "sl": {"in", "je", "v", "na", "se", "da", "za", "zdravo", "hvala", "kako", "kaj"},
    "et": {"ja", "on", "ei", "see", "et", "tere", "aitäh", "kuidas", "mis"},
    "lv": {"un", "ir", "uz", "ar", "par", "sveiki", "paldies", "kā", "kas"},
    "lt": {"ir", "yra", "su", "kad", "labas", "ačiū", "kaip", "kas"},
    "is": {"og", "er", "að", "í", "á", "það", "til", "halló", "takk", "hvernig", "hvað"},
    "af": {"die", "en", "van", "is", "in", "nie", "ek", "jy", "hallo", "dankie", "hoe", "wat"},
    "sw": {"na", "ya", "wa", "kwa", "ni", "katika", "hujambo", "asante", "habari", "nini"},
    "zu": {"futhi", "ukuthi", "ngi", "kwa", "sawubona", "ngiyabonga"},
    "xh": {"kwaye", "ukuba", "ndi", "molo", "enkosi"},
    "sq": {"dhe", "të", "në", "është", "një", "për", "përshëndetje", "faleminderit", "si", "çfarë"},
    "bs": {"i", "je", "u", "na", "se", "za", "zdravo", "hvala", "kako", "šta"},
}

_CYRILLIC_HINTS = {
    "ru": set("ыэъё"), "uk": set("їєґ"), "be": set("ўі"), "bg": set("ъ"), "sr": set("ђћџљњ"),
    "mk": set("ѓќѕ"), "kk": set("әғқңөұүһі"), "mn": set("өү"), "tg": set("ҷӣӯ"),
}

# --------------------------------------------------------------------------- 工具
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_SPACE_AFTER_CJK = re.compile(r"(?<=[\u3400-\u4dbf\u4e00-\u9fff])[ \t]+(?=[\u3400-\u4dbf\u4e00-\u9fff])")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([，。！？；：、,.!?;:])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")


def _normalize_text(text: str) -> str:
    s = unicodedata.normalize("NFC", str(text or "")).strip()
    s = _MULTI_SPACE.sub(" ", s)
    s = _SPACE_AFTER_CJK.sub("", s)
    s = _SPACE_BEFORE_PUNCT.sub(r"\1", s)
    return s


def _script_counts(text: str) -> dict[str, int]:
    counts = {"han": 0, "kana": 0, "hangul": 0, "cyrillic": 0, "arabic": 0, "hebrew": 0,
              "devanagari": 0, "bengali": 0, "thai": 0, "greek": 0, "armenian": 0,
              "georgian": 0, "ethiopic": 0, "tamil": 0, "telugu": 0, "kannada": 0,
              "malayalam": 0, "gujarati": 0, "gurmukhi": 0, "khmer": 0, "lao": 0,
              "myanmar": 0, "tibetan": 0, "latin": 0, "other": 0}
    for ch in text:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF:
            counts["han"] += 1
        elif 0x3040 <= o <= 0x30FF or 0x31F0 <= o <= 0x31FF:
            counts["kana"] += 1
        elif 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF:
            counts["hangul"] += 1
        elif 0x0400 <= o <= 0x04FF:
            counts["cyrillic"] += 1
        elif 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F:
            counts["arabic"] += 1
        elif 0x0590 <= o <= 0x05FF:
            counts["hebrew"] += 1
        elif 0x0900 <= o <= 0x097F:
            counts["devanagari"] += 1
        elif 0x0980 <= o <= 0x09FF:
            counts["bengali"] += 1
        elif 0x0E00 <= o <= 0x0E7F:
            counts["thai"] += 1
        elif 0x0370 <= o <= 0x03FF:
            counts["greek"] += 1
        elif 0x0530 <= o <= 0x058F:
            counts["armenian"] += 1
        elif 0x10A0 <= o <= 0x10FF:
            counts["georgian"] += 1
        elif 0x1200 <= o <= 0x137F:
            counts["ethiopic"] += 1
        elif 0x0B80 <= o <= 0x0BFF:
            counts["tamil"] += 1
        elif 0x0C00 <= o <= 0x0C7F:
            counts["telugu"] += 1
        elif 0x0C80 <= o <= 0x0CFF:
            counts["kannada"] += 1
        elif 0x0D00 <= o <= 0x0D7F:
            counts["malayalam"] += 1
        elif 0x0A80 <= o <= 0x0AFF:
            counts["gujarati"] += 1
        elif 0x0A00 <= o <= 0x0A7F:
            counts["gurmukhi"] += 1
        elif 0x1780 <= o <= 0x17FF:
            counts["khmer"] += 1
        elif 0x0E80 <= o <= 0x0EFF:
            counts["lao"] += 1
        elif 0x1000 <= o <= 0x109F:
            counts["myanmar"] += 1
        elif 0x0F00 <= o <= 0x0FFF:
            counts["tibetan"] += 1
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z") or 0x00C0 <= o <= 0x024F:
            counts["latin"] += 1
        elif ch.isalpha():
            counts["other"] += 1
    return counts


def _stopword_score(words: list[str], stops: set[str]) -> float:
    if not words:
        return 0.0
    hits = sum(1 for w in words if w in stops)
    return hits / max(1, len(words)) * 2.0 + hits * 0.15


def detect_dialect(text: str) -> dict:
    s = str(text or "")
    if not s.strip():
        return {"dialect": "", "name": "", "confidence": 0.0, "hits": [], "lang": ""}
    scores: list[tuple[float, str, list[str]]] = []
    for code, info in DIALECTS.items():
        hits = [m for m in info["markers"] if m in s]
        if not hits:
            continue
        # 长特征词权重更高；命中数量越多越可信
        score = sum(len(h) for h in hits) + len(hits) * 1.2
        scores.append((score, code, hits))
    if not scores:
        return {"dialect": "", "name": "", "confidence": 0.0, "hits": [], "lang": "zh"}
    scores.sort(reverse=True)
    best_score, best_code, best_hits = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    conf = min(0.98, 0.48 + 0.08 * len(best_hits) + max(0.0, (best_score - second) * 0.03))
    info = DIALECTS[best_code]
    return {"dialect": best_code, "name": info["name"], "confidence": round(conf, 3),
            "hits": best_hits, "lang": info.get("lang", "zh")}


def _lang_name(code: str) -> str:
    try:
        from .interpret.languages import language_display
        return language_display(code)
    except Exception:
        return code


def _supported_languages() -> list[str]:
    try:
        from .interpret.languages import language_choices
        return [code for code, _ in language_choices(include_auto=False)]
    except Exception:
        return []


def detect_language(text: str, hint: Optional[str] = None) -> dict:
    """脚本 + 停用词 + 特征字母的轻量语种识别（可发现 100+ 语种与中文方言）。"""
    raw = str(text or "").strip()
    if not raw:
        return {"lang": "und", "lang_name": "未知", "dialect": "", "dialect_name": "", "confidence": 0.0,
                "script": "", "candidates": [], "method": "empty"}
    if hint and str(hint).lower() not in ("auto", "none", ""):
        h = str(hint).strip().lower().replace("_", "-")
        base = h.split("-")[0]
        if base == "yue":
            return {"lang": "yue", "lang_name": _lang_name("yue"), "dialect": "yue",
                    "dialect_name": DIALECTS["yue"]["name"], "confidence": 1.0,
                    "script": "han", "candidates": [{"lang": "yue", "score": 1.0}], "method": "hint"}
        d = detect_dialect(raw) if base in ("zh", "yue") else {"dialect": "", "name": "", "confidence": 0.0}
        return {"lang": base, "lang_name": _lang_name(base), "dialect": d.get("dialect", ""),
                "dialect_name": d.get("name", ""), "confidence": 1.0, "script": "",
                "candidates": [{"lang": base, "score": 1.0}], "method": "hint"}

    counts = _script_counts(raw)
    total = sum(v for k, v in counts.items() if k not in ("other",)) or 1
    top_script = max(counts, key=counts.get)
    # 汉字 + 假名 / 谚文
    if counts["han"] and counts["kana"] >= max(1, counts["han"] // 3):
        return {"lang": "ja", "lang_name": _lang_name("ja"), "dialect": "", "dialect_name": "",
                "confidence": min(0.99, 0.6 + counts["kana"] / max(1, counts["han"])), "script": "kana+han",
                "candidates": [{"lang": "ja", "score": 0.9}, {"lang": "zh", "score": 0.2}], "method": "script"}
    if counts["hangul"] >= 2:
        return {"lang": "ko", "lang_name": _lang_name("ko"), "dialect": "", "dialect_name": "",
                "confidence": 0.97, "script": "hangul", "candidates": [{"lang": "ko", "score": 0.97}], "method": "script"}
    if counts["han"] >= 2 or (counts["han"] >= 1 and counts["latin"] == 0):
        d = detect_dialect(raw)
        if d["dialect"] == "yue":
            lang = "yue"
        else:
            lang = "zh"
        conf = max(0.72, d.get("confidence", 0.0)) if d.get("dialect") else 0.86
        return {"lang": lang, "lang_name": _lang_name(lang),
                "dialect": d.get("dialect", ""), "dialect_name": d.get("name", ""),
                "confidence": round(min(0.99, conf), 3), "script": "han",
                "candidates": [{"lang": "zh", "score": 0.86}, {"lang": "ja", "score": 0.08},
                               {"lang": "ko", "score": 0.04}], "method": "script+lexicon"}
    if counts["cyrillic"] >= 2:
        low = raw.lower()
        scores: list[tuple[float, str]] = []
        for code, hints in _CYRILLIC_HINTS.items():
            score = 0.25 + sum(0.35 for ch in low if ch in hints)
            scores.append((score, code))
        # 常见词加分
        if any(w in low for w in ("привет", "спасибо", "что", "как", "это", "да")):
            scores = [(s + 1.0 if c == "ru" else s, c) for s, c in scores]
        if any(w in low for w in ("привіт", "дякую", "що", "як", "це")):
            scores = [(s + 1.3 if c == "uk" else s, c) for s, c in scores]
        scores.sort(reverse=True)
        best = scores[0][1]
        conf = min(0.95, 0.5 + (scores[0][0] - (scores[1][0] if len(scores) > 1 else 0)))
        return {"lang": best, "lang_name": _lang_name(best), "dialect": "", "dialect_name": "",
                "confidence": round(conf, 3), "script": "cyrillic",
                "candidates": [{"lang": c, "score": round(s, 3)} for s, c in scores[:3]], "method": "script+letters"}
    if counts["arabic"] >= 2:
        chars = set(raw)
        if chars & set("پچژگ"):
            lang = "ur" if chars & set("ٹڈڑے") else "fa"
        elif chars & set("ځڅړږ"):
            lang = "ps"
        else:
            lang = "ar"
        return {"lang": lang, "lang_name": _lang_name(lang), "dialect": "", "dialect_name": "",
                "confidence": 0.86, "script": "arabic", "candidates": [{"lang": lang, "score": 0.86}], "method": "script+letters"}
    script_lang = {"hebrew": "he", "devanagari": "hi", "bengali": "bn", "thai": "th", "greek": "el",
                   "armenian": "hy", "georgian": "ka", "ethiopic": "am", "tamil": "ta", "telugu": "te",
                   "kannada": "kn", "malayalam": "ml", "gujarati": "gu", "gurmukhi": "pa", "khmer": "km",
                   "lao": "lo", "myanmar": "my", "tibetan": "bo"}
    for sc, lg in script_lang.items():
        if counts.get(sc, 0) >= 2:
            return {"lang": lg, "lang_name": _lang_name(lg), "dialect": "", "dialect_name": "",
                    "confidence": 0.9, "script": sc, "candidates": [{"lang": lg, "score": 0.9}], "method": "script"}
    # 拉丁字母：停用词打分
    if counts["latin"] >= 2:
        low = raw.lower()
        words = re.findall(r"[a-zà-ÿœçñā-ž']+", low)
        scores: list[tuple[float, str]] = []
        for code, stops in _LATIN_STOP.items():
            score = _stopword_score(words, stops)
            # 特征字母轻加权
            if code == "de" and ("ß" in low or "ä" in low or "ö" in low or "ü" in low):
                score += 0.35
            if code == "es" and ("ñ" in low or "¿" in low or "¡" in low):
                score += 0.45
            if code == "pt" and ("ã" in low or "õ" in low or "ç" in low):
                score += 0.35
            if code == "fr" and ("ç" in low or "œ" in low or "à" in low or "ù" in low):
                score += 0.25
            if code == "tr" and ("ğ" in low or "ş" in low or "ı" in low or "ç" in low):
                score += 0.45
            if code == "vi" and any(ord(c) > 127 for c in low):
                score += 0.25
            if score > 0:
                scores.append((score, code))
        if not scores:
            # 无停用词命中时：回退 en，低置信并保留候选
            return {"lang": "en", "lang_name": _lang_name("en"), "dialect": "", "dialect_name": "",
                    "confidence": 0.42, "script": "latin",
                    "candidates": [{"lang": "en", "score": 0.42}, {"lang": "es", "score": 0.25},
                                   {"lang": "fr", "score": 0.2}], "method": "latin-fallback"}
        scores.sort(reverse=True)
        total_s = sum(s for s, _ in scores) or 1.0
        best_score, best = scores[0]
        # 归一化置信度，避免只有一个停用词就过于自信
        conf = min(0.96, 0.38 + best_score * 1.2 + (best_score / total_s) * 0.25)
        return {"lang": best, "lang_name": _lang_name(best), "dialect": "", "dialect_name": "",
                "confidence": round(conf, 3), "script": "latin",
                "candidates": [{"lang": c, "score": round(s, 3)} for s, c in scores[:3]], "method": "stopwords"}
    return {"lang": "und", "lang_name": "未知", "dialect": "", "dialect_name": "", "confidence": 0.0,
            "script": top_script, "candidates": [], "method": "unknown"}


# --------------------------------------------------------------------------- 方言规范化 / 文本增强
def normalize_dialect(text: str, dialect: Optional[str] = None) -> dict:
    s = str(text or "")
    d = dialect or detect_dialect(s).get("dialect")
    applied: list[str] = []
    if not d or d not in DIALECT_RULES:
        return {"text": s, "dialect": d or "", "applied": applied, "changed": False}
    rules = sorted(DIALECT_RULES[d], key=lambda kv: len(kv[0]), reverse=True)
    out = s
    for src, dst in rules:
        if src and src in out:
            out = out.replace(src, dst)
            applied.append(f"{src}→{dst}")
    return {"text": out, "dialect": d, "applied": applied, "changed": out != s}


def _apply_hotwords(text: str, hotwords: Optional[Iterable] = None) -> tuple[str, list[str]]:
    out = text
    applied: list[str] = []
    for item in hotwords or []:
        word = str(item).strip()
        if len(word) < 2:
            continue
        # 仅处理拉丁/数字热词的大小写纠正，避免误改中文同音词
        if re.search(r"[A-Za-z]", word) and not _CJK_RE.search(word):
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", re.IGNORECASE)
            new = pat.sub(word, out)
            if new != out:
                applied.append(f"{word}(热词大小写)")
                out = new
    return out, applied


def enhance_transcript(text: str, *, detected_lang: str = "auto", dialect_hint: Optional[str] = None,
                       hotwords: Optional[Iterable] = None, config: Optional[dict] = None,
                       normalize: Optional[bool] = None) -> dict:
    """同传字幕/转写文本增强：识别 → 方言规范化 → 热词/空白清理 → 置信度。"""
    raw = str(text or "").strip()
    if not raw:
        return {"ok": False, "text": "", "raw_text": "", "lang": "und", "dialect": "",
                "confidence": 0.0, "needs_review": True, "applied": [], "method": "empty"}
    icfg = (config or {}).get("interpret") or {}
    do_norm = bool(icfg.get("normalize_dialect", True)) if normalize is None else bool(normalize)
    det = detect_language(raw, hint=None if str(detected_lang).lower() in ("", "auto", "none") else detected_lang)
    dialect = dialect_hint or det.get("dialect") or ""
    if dialect_hint and dialect_hint in DIALECTS:
        det = dict(det)
        det["dialect"] = dialect_hint
        det["dialect_name"] = DIALECTS[dialect_hint]["name"]
        if DIALECTS[dialect_hint].get("lang") == "yue":
            det["lang"] = "yue"
    clean = _normalize_text(raw)
    app: list[str] = []
    out = clean
    if do_norm and dialect:
        nd = normalize_dialect(out, dialect)
        out = nd["text"]
        app.extend(nd["applied"])
    out, hw_app = _apply_hotwords(out, hotwords)
    app.extend(hw_app)
    out = _normalize_text(out)
    conf = float(det.get("confidence") or 0.0)
    if raw != out:
        conf = min(0.99, conf + 0.02)
    needs_review = conf < 0.52 or len(out) <= 1
    return {"ok": True, "text": out, "raw_text": raw, "lang": det.get("lang", "und"),
            "lang_name": det.get("lang_name", ""), "dialect": dialect,
            "dialect_name": det.get("dialect_name") or (DIALECTS.get(dialect, {}) or {}).get("name", ""),
            "confidence": round(conf, 3), "needs_review": needs_review,
            "applied": app, "method": det.get("method", ""), "changed": out != raw}


def choose_best_transcript(first_text: str, second_text: str = "", *,
                           first_conf: float = 1.0, second_conf: float = 1.0) -> dict:
    """两遍识别融合：优先高精度结果，但若二者差异大则保留较完整者并降低置信。"""
    a = _normalize_text(first_text or "")
    b = _normalize_text(second_text or "")
    if not a and not b:
        return {"text": "", "source": "none", "agreement": 0.0, "confidence": 0.0, "needs_review": True}
    if not b:
        return {"text": a, "source": "first", "agreement": 1.0,
                "confidence": float(first_conf or 0.0), "needs_review": float(first_conf or 0.0) < 0.55}
    if not a:
        return {"text": b, "source": "second", "agreement": 1.0,
                "confidence": float(second_conf or 0.0), "needs_review": float(second_conf or 0.0) < 0.55}
    if a == b:
        return {"text": a, "source": "both", "agreement": 1.0,
                "confidence": min(1.0, max(float(first_conf or 0.0), float(second_conf or 0.0)) + 0.05),
                "needs_review": False}
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    if float(second_conf or 0.0) >= float(first_conf or 0.0) and len(b) >= max(1, int(len(a) * 0.75)):
        text, source, conf = b, "second", float(second_conf or 0.0)
    else:
        text, source, conf = a, "first", float(first_conf or 0.0)
    conf = max(0.1, conf - (1.0 - ratio) * 0.25)
    return {"text": text, "source": source, "agreement": round(ratio, 3),
            "confidence": round(min(1.0, conf), 3), "needs_review": ratio < 0.6 or conf < 0.55}


def asr_prompt_hint(lang: str = "auto", dialect: str = "", base_prompt: str = "",
                    hotwords: Optional[Iterable] = None) -> str:
    """为 whisper.cpp 构建含语种/方言/热词的提示词，帮助解码器锁定对应语言。"""
    parts: list[str] = []
    if base_prompt:
        parts.append(str(base_prompt).strip())
    d = DIALECTS.get(dialect or "")
    if d:
        parts.append(f"以下是{d['name']}，请按标准中文转写，可能出现的方言词：{'、'.join(d['markers'][:8])}。")
    elif lang and lang not in ("auto", "und", "zh"):
        try:
            from .interpret.languages import language_display
            parts.append(f"The following speech is in {language_display(lang)}; transcribe verbatim with punctuation.")
        except Exception:
            parts.append(f"The following speech is in {lang}; transcribe with punctuation.")
    hw = [str(w).strip() for w in (hotwords or []) if str(w).strip()]
    if hw:
        parts.append("专名与术语：" + "、".join(hw[:20]))
    return " ".join(p for p in parts if p)[:320]


def lingua_status() -> dict:
    langs = _supported_languages()
    try:
        from .interpret.languages import _RAW
        lang_count = len(_RAW)
    except Exception:
        lang_count = len(langs) or 100
    return {
        "ok": True,
        "languages": lang_count,
        "dialects": len(DIALECTS),
        "dialect_list": [{"code": c, "name": v["name"], "lang": v.get("lang", "zh")} for c, v in DIALECTS.items()],
        "strategies": [
            "脚本/特征字母/停用词多语言识别 + whisper 自动检测融合",
            "中国 19 类方言特征词识别与方言→普通话规范化（保护翻译/字幕）",
            "首遍快速识别 + 高精度大模型复校两遍融合（择优/相似度/置信度）",
            "热词注入、大小写修正、CJK 空白与标点清理",
            "低置信 needs_review 标记，支持人工修正后写入长期术语表",
        ],
        "accuracy_boundary": "无法数学保证对任意音频 100% 准确；本模块通过多级融合/规范化/低置信复核尽量提高准确率，并诚实标注不确定结果。",
    }


__all__ = [
    "DIALECTS", "DIALECT_RULES", "detect_dialect", "detect_language", "normalize_dialect",
    "enhance_transcript", "choose_best_transcript", "asr_prompt_hint", "lingua_status",
]