"""Amika 拟人日常聊天（0.30.0）：轻量本地人格 + 情绪回应 + 多轮记忆，可独立使用，也可作为超模型口吻提示。

边界：本地规则引擎用于快速寒暄/情绪陪伴/短对话兜底，不假装知道未知事实；知识型问题仍交给
Amika-Super 超模型。支持中/英/俄基础口语。
"""
from __future__ import annotations

import datetime as _dt
import random
import re
from typing import Callable, Optional

HUMAN_CHAT_VERSION = "0.30.0-human-chat"

HUMAN_STYLE_PROMPT = (
    "\n[日常聊天口吻]\n"
    "平时像熟人一样自然聊天：先接住对方情绪，再用 1~3 句口语回答，句子短一点，可以带一点温度和小幽默；"
    "不要一上来列条目、讲大道理或自称 AI 模型；不确定的事直接说不确定并反问；记住对方的名字、近况和上下文，"
    "别重复上次说过的话。"
)

_ZH_NAMES = (
    re.compile(r"我(?:叫|的名字是|名字叫)\s*([\u4e00-\u9fffA-Za-z]{1,12})"),
    re.compile(r"称呼我\s*([\u4e00-\u9fffA-Za-z]{1,12})"),
)
_EN_NAMES = (
    re.compile(r"(?:my name is|i am|i'm|call me)\s+([A-Za-z][A-Za-z0-9_\-]{1,20})", re.I),
)
_RU_NAMES = (re.compile(r"меня зовут\s+([A-Za-zА-Яа-яЁё]{2,20})", re.I),)

_EMO_WORDS = {
    "sad": ("难过", "伤心", "想哭", "难受", "委屈", "失落", "sad", "cry", "upset", "груст", "плохо"),
    "tired": ("累", "疲惫", "困", "熬夜", "撑不住", "tired", "exhausted", "sleepy", "устал", "устала"),
    "angry": ("生气", "烦死", "气死", "火大", "讨厌", "angry", "annoyed", "furious", "злюсь", "бесит"),
    "happy": ("开心", "高兴", "太好了", "棒", "爽", "兴奋", "happy", "great", "awesome", "excited", "рад", "супер"),
    "stress": ("压力", "焦虑", "紧张", "考试", "论文", "作业", "deadline", "stress", "anxious", "экзамен", "дедлайн"),
}

_JOKES = {
    "zh": [
        "有一天，小机器人去相亲，对方问它：“你有什么爱好？”它说：“充电五分钟，陪你聊两小时。”",
        "我问镜子谁最会聊天，镜子说：“别照了，你已经把我说沉默了。”",
        "为什么程序员的咖啡总是很苦？因为没有 debug 完，心更苦。",
    ],
    "en": [
        "I told my computer I needed a break, and it said: no problem, I'll go to sleep.",
        "Why did the AI cross the road? To optimize the other side.",
        "My calendar invited me to a meeting about time management. I declined: I didn't have time.",
    ],
    "ru": [
        "— Почему робот не волнуется? — Потому что у него всё по плану.",
        "Я сказал компьютеру, что хочу отдохнуть. Он ответил: «Без проблем, я уже сплю».",
    ],
}


def detect_lang(text: str) -> str:
    s = str(text or "")
    if re.search(r"[\u4e00-\u9fff]", s):
        return "zh"
    if re.search(r"[\u0400-\u04FF]", s):
        return "ru"
    return "en"


def _has(text: str, words: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(w in low for w in words)


class HumanLikeChat:
    """有名字/情绪/短期记忆的本地拟人聊天器（不联网、不依赖模型）。"""

    name = "amika-human-chat"

    def __init__(self, *, name: str = "阿米卡", brain: Optional[Callable[[str, list[dict]], str]] = None,
                 history_limit: int = 20, seed: int = 7, persona_id: str = "amika"):
        self.name = str(name or "阿米卡")
        self.persona_id = str(persona_id or "amika")
        try:
            from .selfmodel.persona import PersonaEngine
            self.persona = PersonaEngine(self.persona_id)
        except Exception:
            self.persona = None
        self.brain = brain
        self.history_limit = max(2, int(history_limit))
        self.history: list[dict] = []
        self.user_name: Optional[str] = None
        self.emotion: str = "neutral"
        self.turns: int = 0
        self._rng = random.Random(seed)

    # ------------------------------------------------------------------ 记忆与状态
    def extract_name(self, text: str) -> Optional[str]:
        for pat in _ZH_NAMES + _EN_NAMES + _RU_NAMES:
            m = pat.search(text)
            if m:
                cand = m.group(1).strip("，。,.!！?？ ")
                if cand and cand.lower() not in ("not", "fine", "ok", "okay", "here", "fine."):
                    return cand[:16]
        return None

    def detect_emotion(self, text: str) -> str:
        for key, words in _EMO_WORDS.items():
            if _has(text, words):
                return key
        return "neutral"

    def _remember(self, role: str, content: str) -> None:
        self.history.append({"role": role, "content": content})
        if len(self.history) > self.history_limit:
            self.history = self.history[-self.history_limit:]

    def status(self) -> dict:
        out = {"ok": True, "engine": type(self).name, "version": HUMAN_CHAT_VERSION,
               "name": self.name, "user_name": self.user_name, "emotion": self.emotion,
               "turns": self.turns, "history_len": len(self.history)}
        if self.persona is not None:
            out["persona"] = self.persona.status()
        return out

    # ------------------------------------------------------------------ 回复
    def reply(self, text: str, *, lang: Optional[str] = None, memory: Optional[list[str]] = None,
              use_brain: bool = True) -> dict:
        raw = str(text or "").strip()
        lg = (lang or detect_lang(raw)) if raw else (lang or "zh")
        call_part = ""
        if not raw:
            reply = {"zh": "嗯？我在呢，怎么突然不说话了？", "en": "Hey, I'm here. What's on your mind?",
                     "ru": "Я здесь. Что случилось?"}.get(lg, "嗯？我在呢。")
            self._remember("user", raw)
            self._remember("assistant", reply)
            return {"ok": True, "text": reply, "engine": type(self).name, "lang": lg, "intent": "silence",
                    "emotion": self.emotion, "user_name": self.user_name, "turns": self.turns}

        found_name = self.extract_name(raw)
        if found_name:
            self.user_name = found_name
        emo = self.detect_emotion(raw)
        self.emotion = emo if emo != "neutral" else self.emotion
        self.turns += 1
        if self.persona is not None and emo != "neutral":
            try:
                self.persona.emotion.observe(raw, as_user=True, update=True)
            except Exception:
                pass
        low = raw.lower().strip(" .!?！。？~～")

        def pick(mapping: dict[str, list[str]]) -> str:
            arr = mapping.get(lg) or mapping["zh"]
            return arr[self._rng.randrange(len(arr))]

        name_bit = self.user_name or ({"zh": "你", "en": "you", "ru": "тебя"}.get(lg, "你"))
        intent = "chat"
        reply = ""

        # 1) 名字 / 自我介绍
        if found_name:
            intent = "introduce"
            if lg == "en":
                reply = pick({"en": [f"Nice to meet you, {found_name}! I'm {self.name}. I'll remember your name."]})
            elif lg == "ru":
                reply = pick({"ru": [f"Очень приятно, {found_name}! Я {self.name}. Запомню твоё имя."]})
            else:
                reply = pick({"zh": [f"你好呀，{found_name}！我是{self.name}，这个名字我记住啦。"]})
        # 2) 情绪优先接住
        elif emo in ("sad", "tired", "angry", "stress"):
            intent = f"emotion_{emo}"
            if emo == "sad":
                reply = pick({
                    "zh": [f"听起来你现在挺难受的，{name_bit}。先别急着把情绪憋回去，想说的话我都在听。",
                           f"抱抱{name_bit}。难受的时候慢一点也没关系，我陪你待一会儿。"],
                    "en": ["That sounds really heavy. I'm here with you — want to tell me what happened?",
                           "I'm sorry you're feeling this way. Take your time; I'm listening."],
                    "ru": ["Мне жаль, что тебе так тяжело. Я рядом, расскажи, если хочешь.",
                           "Обнимаю. Можно не спешить, я послушаю."],
                })
            elif emo == "tired":
                reply = pick({
                    "zh": [f"辛苦啦{name_bit}。先喝口水、活动一下肩颈，今天能早点休息就早点睡。",
                           "听着就有点累。要不先停十分钟，别把自己绷太紧？"],
                    "en": ["You sound worn out. Drink some water and take a real break — you don't have to push through everything.",
                           "That's a lot. Maybe pause for ten minutes and breathe first?"],
                    "ru": ["Ты звучишь уставшим. Попей воды и немного отдохни — не нужно всё тянуть на себе.",
                           "Давай десять минут паузы и глубокий вдох?"],
                })
            elif emo == "angry":
                reply = pick({
                    "zh": ["确实挺让人上火的。先把气说出来，我站你这边，然后我们再想怎么办。",
                           "换我也会烦。要不要先把最气的那一点讲给我听？"],
                    "en": ["That would annoy me too. Vent first — I'm on your side, then we can figure out what to do.",
                           "Fair enough. What's the part that made you angriest?"],
                    "ru": ["Это действительно бесит. Сначала выговорись, я на твоей стороне, потом решим, что делать."],
                })
            else:  # stress
                reply = pick({
                    "zh": ["压力堆在一起真的会喘不过气。挑最小的一件先做五分钟，剩下的我帮你理一理。",
                           "听起来事情不少。先深呼吸一下，要不要我陪你拆成第一步？"],
                    "en": ["When everything piles up it feels suffocating. Pick the tiniest first step — I can help you sort the rest.",
                           "That's a lot on your plate. Breathe first; want to break it into one small step?"],
                    "ru": ["Когда всё сразу — трудно дышать. Выбери самый маленький шаг на пять минут, а остальное разберём вместе."],
                })
        # 3) 问候
        elif (low in ("你好", "嗨", "哈喽", "hi", "hello", "hey", "привет", "здравствуй", "在吗", "在不在")
              or (len(low) <= 8 and _has(low, ("你好", "嗨", "哈喽", "hi", "hello", "hey", "привет")))):
            intent = "greeting"
            greet = self._greeting(lg, name_bit)
            reply = greet
        elif _has(raw, ("你好吗", "最近怎么样", "最近好吗", "在干嘛", "在做什么", "how are you", "what are you doing",
                        "как дела", "чем занимаешься")):
            intent = "smalltalk_status"
            reply = pick({
                "zh": ["我挺好的，在陪你聊天呀。你呢，今天过得怎么样？",
                       "还不错，脑子挺清醒的。你那边今天有什么开心事吗？"],
                "en": ["I'm doing well — hanging out with you. How's your day going?",
                       "Pretty good and awake. Anything nice happen today?"],
                "ru": ["У меня всё хорошо, я тут с тобой. А как твой день?",
                       "Неплохо. Что хорошего сегодня было?"],
            })
        # 4) 感谢 / 夸奖
        elif _has(raw, ("谢谢", "多谢", "thank", "thanks", "спасибо", "你真好", "喜欢你")):
            intent = "thanks"
            reply = pick({
                "zh": ["不客气呀，跟我还这么见外干嘛。", "嘿嘿，能帮上你就好。"],
                "en": ["You're welcome — no need to be so formal with me.", "Anytime, glad I could help."],
                "ru": ["Пожалуйста, со мной можно без формальностей.", "Всегда рада помочь."],
            })
        # 5) 道别
        elif _has(raw, ("再见", "拜拜", "晚安", "先走了", "bye", "good night", "пока", "до свидания", "спокойной ночи")):
            intent = "farewell"
            reply = pick({
                "zh": ["好呀，回头见。记得照顾好自己，有事随时喊我。", "晚安/拜拜，{n}明天见！".format(n=name_bit)],
                "en": ["See you later. Take care of yourself, and call me anytime.", "Bye! Talk to you soon."],
                "ru": ["До встречи. Береги себя и пиши, если что.", "Пока! До скорого."],
            })
        # 6) 身份
        elif _has(raw, ("你是谁", "你叫什么", "what's your name", "who are you", "как тебя зовут", "кто ты")):
            intent = "identity"
            reply = pick({
                "zh": [f"我是{self.name}，住在你电脑里的搭子。平时陪你聊天，也能帮你干活。",
                       f"我叫{self.name}，算是你的桌面伙伴吧——会听你说话，也会记着你的事。"],
                "en": [f"I'm {self.name}, your desktop buddy. I chat with you and help with tasks too."],
                "ru": [f"Я {self.name}, твой друг на компьютере. Могу поболтать и помочь с делами."],
            })
        # 7) 笑话 / 无聊
        elif _has(raw, ("笑话", "逗我", "好笑", "joke", "funny", "шутк", "скучно", "无聊", "bored")):
            intent = "joke"
            reply = _JOKES.get(lg, _JOKES["zh"])[self._rng.randrange(len(_JOKES.get(lg, _JOKES["zh"])))]
        # 8) 吃饭 / 生活关心
        elif _has(raw, ("吃饭", "吃了吗", "饿", "吃什么", "hungry", "eat", " Lunch", "dinner", "еда", "есть", "голод")):
            intent = "care"
            reply = pick({
                "zh": [f"{name_bit}先别饿着自己，去吃点热的吧。随便面条、盖饭都比空着肚子强。",
                           "吃饭这件事别糊弄，吃点喜欢的，心情也会好一点。"],
                "en": ["Don't skip meals — grab something warm, even a simple bowl of noodles counts."],
                "ru": ["Не пропускай еду — возьми что-нибудь тёплое, даже простой суп подойдёт."],
            })
        # 9) 时间/日期
        elif _has(raw, ("几点", "现在时间", "今天星期几", "今天几号", "what time", "what day", "который час", "какое сегодня число")):
            intent = "time"
            now = _dt.datetime.now()
            if lg == "en":
                reply = now.strftime("It's %H:%M, %A, %B %d.")
            elif lg == "ru":
                reply = now.strftime("Сейчас %H:%M, %d.%m.%Y.")
            else:
                reply = now.strftime("现在 %H:%M，%Y年%m月%d日，星期") + "一二三四五六日"[now.weekday()]
        # 10) 让本地引擎回答不了的问题：有 brain 就交给超模型，否则诚实反问
        else:
            intent = "open"
            if self.brain is not None and use_brain:
                try:
                    out = str(self.brain(raw, list(self.history[-10:])) or "").strip()
                    if out:
                        reply = out
                except Exception:
                    reply = ""
            if not reply:
                if lg == "en":
                    reply = self._followup_en(raw)
                elif lg == "ru":
                    reply = "Хм, интересно. Расскажи чуть подробнее — что ты об этом думаешь?"
                else:
                    reply = self._followup_zh(raw)

        if memory:
            mem = [str(m) for m in memory if str(m).strip()]
            if mem and intent in ("open", "greeting", "smalltalk_status") and len(raw) < 60:
                # 只在自然的时候轻轻带一句记忆，避免生硬报档案
                if lg == "zh" and any("喜欢" in m or "在" in m for m in mem[-1:]):
                    pass  # 保留自然口吻，不强行复述
        self._remember("user", raw)
        self._remember("assistant", reply)
        return {"ok": True, "text": reply, "engine": type(self).name, "lang": lg, "intent": intent,
                "emotion": self.emotion, "user_name": self.user_name, "turns": self.turns}

    def _greeting(self, lg: str, name_bit: str) -> str:
        if lg == "en":
            return f"Hey{', ' + self.user_name if self.user_name else ''}! Good to see you. How's it going?"
        if lg == "ru":
            return f"Привет{', ' + self.user_name if self.user_name else ''}! Как ты сегодня?"
        if self.user_name:
            return f"嗨，{self.user_name}！我在呢。今天感觉怎么样？"
        return self._rng.choice(["嗨！我在呢，今天过得怎么样？", "你好呀，见到你挺好的。想聊点什么？"])

    def _followup_zh(self, raw: str) -> str:
        s = raw.strip("？?。.!！ ")
        if s.endswith(("吗", "呢", "么")) or "怎么" in s or "为什么" in s or "如何" in s:
            return "这个我还真不敢乱说，怕误导你。你更在意的是哪一部分？我们可以一起捋一捋。"
        if any(k in s for k in ("帮我", "怎么办", "建议")):
            return "可以呀，我先听听具体情况：现在最卡住你的那一步是什么？"
        return self._rng.choice([
            "嗯嗯，我在听。然后呢？",
            "有点意思，你再多说一点？",
            "我懂你的意思。你自己是怎么想的？",
            "原来是这样。那你现在感觉怎么样？",
        ])

    def _followup_en(self, raw: str) -> str:
        if raw.strip().endswith("?"):
            return "I'm not sure I can answer that reliably. What part matters most to you? We can think it through."
        return self._rng.choice(["Mm, I'm listening. What happened next?", "That's interesting — tell me more.",
                                 "I see. How do you feel about it?"])

    def reset(self) -> None:
        self.history.clear()
        self.user_name = None
        self.emotion = "neutral"
        self.turns = 0


def chat_cli(argv: Optional[list[str]] = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Amika 拟人日常聊天")
    ap.add_argument("text", nargs="?", default="")
    ap.add_argument("--lang", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    chat = HumanLikeChat()
    out = chat.reply(args.text, lang=args.lang)
    print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else out["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(chat_cli())