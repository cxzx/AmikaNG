"""AmikaNG 自研数字人引擎（0.20.0）—— 纯 Python 标准库的角色 / 表情 / 口型（viseme）/ 语音驱动状态机。

设计参考开源数字人项目的通用做法（只借鉴思路，代码全部自研、零第三方依赖）：
  * Open-LLM-VTuber：实时对话 + 角色形象 + 表情 + 字幕 + 语音输出的一体化数字人界面
  * Fay：数字人框架（ASR 输入 → 对话 → TTS 输出 → 动作/表情驱动）
  * Live2D / Cubism 风格：分层角色（头发/龙角/脸/眼睛/腮红/嘴/服装）与眨眼、视线跟随、口型同步
  * Linly-Talker / SadTalker / MuseTalk / HeyGem / DUIX 等：说话口型（lip-sync）与情绪驱动

本模块不依赖任何模型文件：为 Web/PWA 前端（Canvas 2D 自绘龙女数字人）、Tkinter 桌面窗口与助手提供
统一的角色配置、情绪推断、口型序列与状态描述；前端据此做呼吸、眨眼、视线跟随、摸头脸红、说话口型、
TTS 朗读（浏览器 speechSynthesis）与语音输入（WebKit 语音识别，可用时）。可随时替换成 Live2D 模型。

提供：
  * CHARACTERS / get_character()        —— 内置角色（龙女艾米卡 / 职业助手凌 / 精灵露娜）
  * infer_emotion(text)                 —— 从回复文本推断情绪与强度
  * viseme_sequence(text) / lip_sync()  —— 文本 → 口型（a/e/i/o/u/m/f/c/rest）与预计时长
  * build_state(character, emotion, speaking, text) —— 统一数字人状态
  * format_characters() / preview()     —— 文本/JSON 展示
"""
from __future__ import annotations

import json
import re
from typing import Optional

# ---------------------------------------------------------------------------- 角色库
CHARACTERS: dict[str, dict] = {
    "longnv": {
        "id": "longnv", "name": "艾米卡", "title": "东方青龙 · 真人感 AI 助手",
        "style": "东方青龙小龙女 · 真人比例 · 温婉可靠",
        "hair": "#121e2c", "hair_dark": "#0a121c", "horn": "#70cac4", "horn_dark": "#2f8a86",
        "skin": "#f7e0cd", "eye": "#2e949c", "dress": "#165474", "dress_dark": "#0c2e48",
        "accent": "#4fd1c5", "blush": "#ee9696", "bg_top": "#10202c", "bg_bottom": "#081018",
        "voice_lang": "zh-CN", "voice_pitch": 1.06, "voice_rate": 1.0,
        "greeting": "你好，我是艾米卡——东方青龙化身的小龙女，也是你的 AI 助手。",
        "persona": "温婉、聪慧、沉稳可靠的东方青龙小龙女助手",
    },
    "professional": {
        "id": "professional", "name": "凌", "title": "职业数字人助理", "style": "商务简洁 · 高效专业",
        "hair": "#2b2f3a", "hair_dark": "#171a21", "horn": "#9aa7bd", "horn_dark": "#6d7890",
        "skin": "#ffe3d3", "eye": "#5b8def", "dress": "#1e3a5f", "dress_dark": "#13263f",
        "accent": "#5b8def", "blush": "#ff9aa2", "bg_top": "#141c2b", "bg_bottom": "#0a0f18",
        "voice_lang": "zh-CN", "voice_pitch": 0.92, "voice_rate": 1.05,
        "greeting": "你好，我是凌。请告诉我需要处理的事项。",
        "persona": "沉稳、干练、条理清晰的职业助理",
    },
    "fairy": {
        "id": "fairy", "name": "露娜", "title": "星光小精灵", "style": "元气可爱 · 活泼俏皮",
        "hair": "#ffd6e8", "hair_dark": "#e3a6c4", "horn": "#ffe08a", "horn_dark": "#d9b04e",
        "skin": "#ffe6d8", "eye": "#ff6fa5", "dress": "#8f5bd6", "dress_dark": "#5b3797",
        "accent": "#ff8fb1", "blush": "#ff9aa2", "bg_top": "#241a3a", "bg_bottom": "#120c22",
        "voice_lang": "zh-CN", "voice_pitch": 1.25, "voice_rate": 1.1,
        "greeting": "嗨嗨～我是露娜！今天想一起做什么呀？",
        "persona": "元气满满、爱用感叹号的小精灵",
    },
}

EMOTIONS = ("neutral", "happy", "sad", "angry", "surprised", "shy", "thinking")
EMOTION_LABELS = {
    "neutral": "平静", "happy": "开心", "sad": "难过", "angry": "生气",
    "surprised": "惊讶", "shy": "害羞", "thinking": "思考",
}

# ---------------------------------------------------------------------------- 角色
def get_character(character_id: Optional[str] = None, config: Optional[dict] = None) -> dict:
    """按 id 或 config.ui.character 取角色；未知 id 回退 longnv。"""
    cid = str(character_id or "").strip().lower()
    if not cid and isinstance(config, dict):
        ui = config.get("ui") if isinstance(config.get("ui"), dict) else {}
        cid = str(ui.get("character") or ui.get("avatar") or "").strip().lower()
    key = cid if cid in CHARACTERS else "longnv"
    ch = dict(CHARACTERS.get(key) or CHARACTERS["longnv"])
    ch["persona_id"] = {"longnv": "amika", "professional": "professional", "fairy": "genki"}.get(key, "amika")
    ch["emotion_backend"] = "selfmodel.persona (numpy ndarray)"
    return ch


def list_characters() -> list[dict]:
    return [dict(c) for c in CHARACTERS.values()]


def format_characters() -> str:
    lines = ["AmikaNG 自研数字人角色库（config.json → ui.character 可切换）："]
    for c in CHARACTERS.values():
        lines.append(f"  · {c['id']:<12} {c['name']}（{c['title']}）— {c['style']}  主题色 {c['accent']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- 情绪推断
_EMOTION_WORDS: dict[str, list[str]] = {
    "angry": ["生气", "愤怒", "气死", "可恶", "混蛋", "滚开", "恼火", "气炸", "愤怒", "angry", "furious", "hate", "讨厌死了"],
    "sad": ["难过", "伤心", "悲伤", "哭", "呜", "遗憾", "抱歉", "对不起", "失败", "心碎", "失落", "sad", "sorry", "cry", "unfortunately"],
    "surprised": ["惊讶", "震惊", "天哪", "居然", "竟然", "哇", "真的吗", "不会吧", "竟然", "amazing", "wow", "really?!", "surprised"],
    "shy": ["害羞", "脸红", "不好意思", "嘻嘻", "人家", "讨厌啦", "shy", "blush", "///"],
    "happy": ["开心", "高兴", "太好了", "恭喜", "成功", "太棒了", "喜欢", "爱你", "哈哈", "耶", "完成", "搞定", "棒", "赞", "happy", "great", "awesome", "congrats", "success", "😊", "😄", "😁", "🎉", "❤", "✨"],
    "thinking": ["让我想想", "思考", "分析", "首先", "步骤", "方案", "建议", "可能", "或许", "计划", "thinking", "let me think", "step", "plan"],
}
_NEGATIONS = ("不", "没", "别", "非", "not ", "don't ", "no ")


def infer_emotion(text: str) -> dict:
    """从回复文本推断情绪（规则打分，纯确定性）：返回 {emotion, label, intensity, scores}。"""
    s = str(text or "")
    low = s.lower()
    scores: dict[str, float] = {k: 0.0 for k in _EMOTION_WORDS}
    for emo, words in _EMOTION_WORDS.items():
        for w in words:
            idx = low.find(w.lower())
            if idx < 0:
                continue
            prefix = low[max(0, idx - 3):idx]
            if any(prefix.endswith(neg) for neg in _NEGATIONS):
                scores[emo] -= 0.5
            else:
                scores[emo] += 1.5 if len(w) >= 2 else 0.8
    # 标点与表情符号
    if "！" in s or "!" in s:
        scores["happy"] += 0.4 * min(3, s.count("！") + s.count("!"))
    if "？" in s or "?" in s:
        scores["surprised"] += 0.3 * min(3, s.count("？") + s.count("?"))
    if "…" in s or "..." in s:
        scores["thinking"] += 0.5
    if "😢" in s or "😭" in s or "😞" in s:
        scores["sad"] += 2.0
    if "😡" in s or "😠" in s:
        scores["angry"] += 2.0
    if "😳" in s or "😊" in s and not scores["sad"]:
        scores["shy"] += 0.8
    if "🤔" in s:
        scores["thinking"] += 2.0
    if "😮" in s or "😲" in s:
        scores["surprised"] += 2.0
    # 长段落默认带一点“思考/说明”气质
    if len(s) > 220 and max(scores.values(), default=0) < 1.5:
        scores["thinking"] += 0.6
    best, best_score = "neutral", 0.0
    # 优先级：强情绪优先（同分按 angry > sad > surprised > shy > happy > thinking）
    priority = ("angry", "sad", "surprised", "shy", "happy", "thinking")
    for emo in priority:
        val = scores.get(emo, 0.0)
        if val > best_score:
            best, best_score = emo, val
    if best_score <= 0:
        best = "neutral"
    intensity = round(min(1.0, 0.35 + best_score / 4.0), 2) if best != "neutral" else 0.25
    return {"emotion": best, "label": EMOTION_LABELS.get(best, best), "intensity": intensity,
            "scores": {k: round(v, 2) for k, v in scores.items() if v}}


# ---------------------------------------------------------------------------- 口型（viseme）
_VOWEL_MAP = {
    "a": "a", "ā": "a", "á": "a", "ǎ": "a", "à": "a", "а": "a",
    "o": "o", "ō": "o", "ó": "o", "ǒ": "o", "ò": "o", "о": "o",
    "e": "e", "ē": "e", "é": "e", "ě": "e", "è": "e", "е": "e", "э": "e",
    "i": "i", "ī": "i", "í": "i", "ǐ": "i", "ì": "i", "и": "i", "y": "i",
    "u": "u", "ū": "u", "ú": "u", "ǔ": "u", "ù": "u", "у": "u", "ü": "u", "ǖ": "u", "ǘ": "u", "ǚ": "u", "ǜ": "u",
}
_LABIAL = set("mbp")
_LABIODENTAL = set("fv")
_CLOSED = set("wq")
_SIBILANT = set("szc xj q ch sh zh r")
_PUNCT = set("，。！？、；：,.!?;:\n\r\t 　\"'“”‘’()（）[]【】{}<>《》-—_~`|/\\")


def viseme_sequence(text: str, *, max_len: int = 120) -> list[str]:
    """把文本映射为口型序列：a/e/i/o/u（元音口型）、m（闭唇）、f（唇齿）、c（其它辅音）、rest（停顿/标点）。"""
    out: list[str] = []
    s = str(text or "")
    for raw in s:
        if len(out) >= max_len:
            break
        ch = raw.lower()
        if ch in _PUNCT or ch.isspace() or not ch.isalnum():
            if out and out[-1] != "rest":
                out.append("rest")
            continue
        if ch in _VOWEL_MAP:
            out.append(_VOWEL_MAP[ch])
        elif ch in _LABIAL:
            out.append("m")
        elif ch in _LABIODENTAL:
            out.append("f")
        elif ch in _CLOSED:
            out.append("u")
        elif "\u4e00" <= ch <= "\u9fff":
            # 无拼音库时的确定性近似：按字码分散到不同元音/辅音口型，保证中文说话时口型自然变化
            out.append(("a", "e", "i", "o", "u", "a", "e", "i", "o", "u", "c", "c", "m", "f")[(ord(ch) * 7 + len(out)) % 14])
        elif ch.isdigit():
            out.append("c")
        else:
            out.append("c")
    while out and out[-1] == "rest":
        out.pop()
    return out or ["rest"]


def strip_for_speech(text: str, *, max_len: int = 600) -> str:
    """去掉 Markdown 符号/代码块，生成适合朗读的纯文本。"""
    s = str(text or "")
    s = re.sub(r"```.*?```", " 代码块 ", s, flags=re.S)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[#>*_~|-]{1,}", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_len]


def lip_sync(text: str, *, cps: float = 9.0) -> dict:
    """生成口型序列与预计说话时长（中文按 3.6 字/秒、英文按 9 字符/秒的混合估算）。"""
    clean = strip_for_speech(text)
    vis = viseme_sequence(clean)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", clean))
    other = max(0, len(clean) - cjk)
    seconds = cjk / 3.8 + other / max(1.0, float(cps))
    duration_ms = int(max(600, min(60000, seconds * 1000)))
    return {"visemes": vis, "duration_ms": duration_ms, "chars": len(clean)}


def infer_emotion_ndarray(text: str, persona_id: Optional[str] = None):
    """自研 NumPy/ndarray 情绪概率入口：返回 ndarray(7,)（供数字人/训练/索引复用）。"""
    from .selfmodel.persona import score_text
    return score_text(text, persona_id=persona_id)["probs"].copy()


def build_state(character: Optional[dict] = None, *, emotion: str = "auto", speaking: bool = False,
                text: str = "", config: Optional[dict] = None) -> dict:
    """统一数字人状态（供 /api/chat 返回给前端 Canvas / Tk 窗口使用）。"""
    ch = character or get_character(config=config)
    if emotion in (None, "", "auto"):
        emo = infer_emotion(text)
    else:
        emo = {"emotion": emotion if emotion in EMOTIONS else "neutral",
               "label": EMOTION_LABELS.get(emotion, "平静"), "intensity": 0.7, "scores": {}}
    sync = lip_sync(text) if text else {"visemes": [], "duration_ms": 0, "chars": 0}
    return {
        "character": {"id": ch["id"], "name": ch["name"], "title": ch["title"]},
        "emotion": emo["emotion"], "emotion_label": emo["label"], "intensity": emo.get("intensity", 0.5),
        "speaking": bool(speaking), "visemes": sync["visemes"], "duration_ms": sync["duration_ms"],
        "speech_text": strip_for_speech(text), "lip_sync": sync,
    }


def preview(config: Optional[dict] = None, text: str = "你好呀～我是 Amika，你的本地数字人助手！") -> str:
    ch = get_character(config=config)
    st = build_state(ch, text=text, speaking=True)
    return (f"角色：{ch['name']}（{ch['id']} · {ch['title']}）\n"
            f"情绪：{st['emotion_label']}（{st['emotion']}, 强度 {st['intensity']}）\n"
            f"口型：{' '.join(st['visemes'][:24])}…（共 {len(st['visemes'])} 帧，约 {st['duration_ms']} ms）\n"
            f"朗读文本：{st['speech_text']}")


def summary(config: Optional[dict] = None) -> dict:
    ch = get_character(config=config)
    return {"characters": [c["id"] for c in CHARACTERS.values()], "default": ch["id"],
            "emotions": list(EMOTIONS), "engine": "amika-self-drawn-canvas-v1"}


def cli_demo(as_json: bool = False) -> str:
    if as_json:
        return json.dumps({"characters": list_characters(), "state": build_state(text="太好了，恭喜你！")},
                          ensure_ascii=False, indent=2)
    return format_characters() + "\n\n" + preview()