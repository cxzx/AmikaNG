"""全球语言：识别对方在用什么语言，并要求成员用同一种语言回答（2026-12-27）。

老板要求「他们能听懂全球语言」。分两件事：
* **听懂**：文字由模型侧理解（主力模型都是多语的）；语音由 vosk 按语种离线转写
  （见 voice.py，模型在 D:\\AmikaNG\\models\\vosk-<lang>）。
* **说对语言**：检测对方语言后，在派活时注入「必须用 X 回答」的硬指令，
  并且要求：能说就说准，不确定的地方明说，不许拿「我听不懂」当挡箭牌，
  也不许把对方语言答成中文——除非对方主动要中文。

支持面（代码里的 LANGS）：中文、英语、俄语、西班牙语、葡萄牙语、法语、德语、
意大利语、日语、韩语、阿拉伯语、土耳其语、越南语、印尼语、泰语、印地语、乌克兰语、波兰语、荷兰语。
语音转写模型按需下载（`python lang.py fetch es`），文字理解不依赖模型。

命令行：
    python lang.py detect "Здравствуйте, нужен отчёт"   # 判断语言
    python lang.py say "..."                            # 打印注入指令
    python lang.py langs                                # 支持语种表
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# code: 中文名 / 代表符号 / SAPI 可用底音（zh 走 voice.profile，其余用系统音色）
LANGS: dict[str, dict] = {
    "zh": {"name": "中文", "sapi": ["Microsoft Kangkang", "Microsoft Huihui", "Microsoft Yaoyao"]},
    "en": {"name": "英语", "sapi": ["Microsoft David", "Microsoft Zira", "Microsoft Mark"]},
    "ru": {"name": "俄语", "sapi": ["Microsoft Pavel", "Microsoft Irina"]},
    "es": {"name": "西班牙语", "sapi": ["Microsoft David"]},
    "pt": {"name": "葡萄牙语", "sapi": ["Microsoft David"]},
    "fr": {"name": "法语", "sapi": ["Microsoft Zira"]},
    "de": {"name": "德语", "sapi": ["Microsoft David"]},
    "it": {"name": "意大利语", "sapi": ["Microsoft Zira"]},
    "ja": {"name": "日语", "sapi": ["Microsoft Huihui"]},
    "ko": {"name": "韩语", "sapi": ["Microsoft Huihui"]},
    "ar": {"name": "阿拉伯语", "sapi": ["Microsoft David"]},
    "tr": {"name": "土耳其语", "sapi": ["Microsoft David"]},
    "vi": {"name": "越南语", "sapi": ["Microsoft Zira"]},
    "id": {"name": "印尼语", "sapi": ["Microsoft David"]},
    "th": {"name": "泰语", "sapi": ["Microsoft Zira"]},
    "hi": {"name": "印地语", "sapi": ["Microsoft David"]},
    "uk": {"name": "乌克兰语", "sapi": ["Microsoft Pavel"]},
    "pl": {"name": "波兰语", "sapi": ["Microsoft Zira"]},
    "nl": {"name": "荷兰语", "sapi": ["Microsoft David"]},
}

# 拉丁字母语种的判别词（出现越多越像）
STOP = {
    "en": "the and you for with this that have not are was what from your our it is to of".split(),
    "es": "el la los las que de en y un una para con por no se es está gracias hola necesito".split(),
    "pt": "o a os as que de em e um uma para com por não é está obrigado olá preciso".split(),
    "fr": "le la les des que de et un une pour avec pas est vous nous merci bonjour besoin".split(),
    "de": "der die das und ist nicht mit für ein eine zu den von ich wir danke bitte brauche".split(),
    "it": "il lo la gli le di e un una per con non è sono grazie ciao bisogno".split(),
    "id": "yang dan di ini itu untuk dengan tidak saya kami terima kasih butuh".split(),
    "tr": "ve bir bu için ile değil ben biz teşekkür merhaba lazım".split(),
    "vi": "và của là không cho với này tôi chúng tôi cảm ơn xin chào cần".split(),
    "pl": "i jest nie na z do dla że się to ten dziękuję cześć potrzebuję".split(),
    "nl": "de het een en is niet met voor van ik wij dank hallo nodig".split(),
}


def _script(text: str) -> str:
    # 假名要先于汉字判：日语整句里大量是汉字，先判 han 会把日语读成中文
    if re.search(r"[\u3040-\u30ff]", text):
        return "kana"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "han"
    if re.search(r"[\uac00-\ud7af]", text):
        return "hangul"
    if re.search(r"[\u0400-\u04ff]", text):
        return "cyrillic"
    if re.search(r"[\u0600-\u06ff]", text):
        return "arabic"
    if re.search(r"[\u0e00-\u0e7f]", text):
        return "thai"
    if re.search(r"[\u0900-\u097f]", text):
        return "devanagari"
    if re.search(r"[A-Za-z]", text):
        return "latin"
    return "unknown"


def detect(text: str) -> str:
    """粗粒度语种判定：够用来决定「用哪种语言回」，不做学术级识别。"""
    t = (text or "").strip()
    if not t:
        return "zh"
    s = _script(t)
    if s == "kana":
        return "ja"
    if s == "hangul":
        return "ko"
    if s == "han":
        return "zh"
    if s == "cyrillic":
        # 乌克兰语特征字母 і ї є ґ
        if re.search(r"[іїєґ]", t.lower()):
            return "uk"
        return "ru"
    if s == "arabic":
        return "ar"
    if s == "thai":
        return "th"
    if s == "devanagari":
        return "hi"
    if s == "latin":
        low = " " + re.sub(r"[^a-zà-ÿ\s]", " ", t.lower()) + " "
        best, best_n = "en", 0
        for code, words in STOP.items():
            n = sum(1 for w in words if f" {w} " in low)
            if n > best_n:
                best, best_n = code, n
        if best_n == 0 and re.search(r"[ñ¿¡]", t.lower()):
            return "es"
        if best_n == 0 and re.search(r"[ãõç]", t.lower()):
            return "pt"
        return best
    return "zh"


def name(code: str) -> str:
    return LANGS.get(code, {}).get("name", code)


def instruction(text: str, member: str = "") -> str:
    """派活时注入的语言硬指令。中文提问不注入，省上下文。"""
    code = detect(text)
    if code == "zh":
        return ""
    n = name(code)
    return (
        f"\n【语言｜必须遵守】对方使用的是{n}（{code}）。你必须用{n}回答，"
        f"专业名词可并列中文原文一次；不要整段翻成中文，也不要用「我听不懂」推掉。"
        "确实拿不准的词，用对方的语言说清「这里我不确定」再给结论。"
        "代码、命令、路径保持原样，不要翻译。"
    )


def reply_hint(code: str) -> str:
    n = name(code)
    return f"用{n}回答；术语可并列中文；数字与命令原样。"


def ability(member: str) -> list[str]:
    """成员的语言能力：全员 zh/en/ru，性格开放度高的多两三门。"""
    base = ["zh", "en", "ru"]
    try:
        import persona
        o = float(persona.P.get(member, {}).get("o", 0.5))
    except Exception:  # noqa: BLE001
        o = 0.5
    extra = ["es", "de", "ja", "fr", "pt", "ko"] if o >= 0.75 else (["es", "ja"] if o >= 0.6 else ["es"])
    return base + extra


def sapi_voice(code: str, prefer_male: bool = True) -> str:
    vs = LANGS.get(code, LANGS["en"])["sapi"]
    return vs[0] if prefer_male or len(vs) == 1 else vs[1]


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "langs"
    if cmd == "detect":
        code = detect(" ".join(argv[2:]))
        print(f"{code}\t{name(code)}")
        return 0
    if cmd == "say":
        print(instruction(" ".join(argv[2:])) or "（中文，不注入）")
        return 0
    if cmd == "langs":
        for c, v in LANGS.items():
            print(f"{c:<3} {v['name']:<5} SAPI: {', '.join(x.replace('Microsoft ','') for x in v['sapi'])}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))