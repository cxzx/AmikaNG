"""Amika 自研会议与视频字幕同传（0.30.0）。

* SelfMeeting：自研会议记录——按时间轴/发言人沉淀转写，抽取式生成纪要、决策、待办与风险；
  可读取 WAV 用自研 VAD + 自研 ASR 分段转写（不调用外部会议服务）。
* 视频字幕同传：读取/翻译 SRT，生成 SRT/VTT/ASS；从 WAV 用 VAD + 自研 ASR 生成带时间轴字幕；
  支持流式字幕会话；内置中英俄常用口语短语表，未覆盖句子如实标记“未翻译”，不编造译文。

边界：摘要是抽取式规则算法，不是生成式长文写作；短语翻译表只覆盖常用口语/会议套话，
不能替代完整机器翻译大模型；视频画面解码不在本模块内（输入为音频或已有字幕）。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import wave
from pathlib import Path
from typing import Callable, Iterable, Optional

MEDIA_VERSION = "0.30.0-selfmedia"

# --------------------------------------------------------------------------- 自研短语翻译表
_LEX_ZH_EN = {
    "大家好": "Hello everyone", "你好": "Hello", "您好": "Hello", "早上好": "Good morning",
    "下午好": "Good afternoon", "晚上好": "Good evening", "谢谢": "Thank you", "多谢": "Thanks a lot",
    "不客气": "You're welcome", "对不起": "Sorry", "没关系": "It's okay", "再见": "Goodbye",
    "我们开始吧": "Let's begin", "我们开始": "Let's start", "开会": "start the meeting",
    "会议": "meeting", "今天的会议": "today's meeting", "议题": "topic", "议程": "agenda",
    "结论": "conclusion", "决定": "decide", "待办": "action item", "负责人": "owner",
    "截止日期": "deadline", "下一步": "next step", "问题": "question", "风险": "risk",
    "进度": "progress", "计划": "plan", "预算": "budget", "客户": "client", "项目": "project",
    "团队": "team", "产品": "product", "测试": "test", "发布": "release", "上线": "go live",
    "我需要": "I need", "我们需要": "we need", "请": "please", "谢谢大家": "thank you all",
    "可以吗": "is that okay", "没问题": "no problem", "明白了": "understood", "我同意": "I agree",
    "不同意": "I disagree", "我不确定": "I'm not sure", "让我想想": "let me think",
    "欢迎": "welcome", "介绍": "introduce", "今天": "today", "明天": "tomorrow", "本周": "this week",
    "下周": "next week", "完成": "finish", "开始": "start", "结束": "end", "大家": "everyone",
    "老师": "teacher", "同学": "classmate", "工作": "work", "学习": "study", "生活": "life",
    "喜欢": "like", "需要": "need", "帮助": "help", "时间": "time", "视频": "video",
    "字幕": "subtitle", "翻译": "translation", "语言": "language", "中文": "Chinese", "英语": "English",
    "俄语": "Russian", "谢谢你的帮助": "thank you for your help", "很高兴认识你": "nice to meet you",
    "最近怎么样": "how have you been", "我很好": "I'm fine", "我累了": "I'm tired",
    "没有问题": "no problem", "马上": "right away", "稍等": "please wait a moment",
    "请稍等": "please wait a moment", "我们看看": "let's take a look",
    "这个方案": "this proposal", "这个想法": "this idea", "非常重要": "very important",
    "注意": "pay attention", "安全": "safety", "质量": "quality", "成本": "cost", "资源": "resources",
    "数据": "data", "报告": "report", "文档": "document", "邮件": "email", "电话": "phone",
    "会议纪要": "meeting minutes", "纪要": "minutes", "行动项": "action items",
}
_LEX_EN_ZH = {v.lower(): k for k, v in _LEX_ZH_EN.items()}
_LEX_ZH_RU = {
    "你好": "Привет", "您好": "Здравствуйте", "大家好": "Всем привет", "谢谢": "Спасибо",
    "不客气": "Пожалуйста", "对不起": "Извините", "再见": "До свидания", "是": "да", "不是": "нет",
    "好的": "хорошо", "没问题": "без проблем", "会议": "встреча", "开会": "начнём встречу",
    "议题": "тема", "议程": "повестка", "结论": "вывод", "决定": "решение", "待办": "задача",
    "负责人": "ответственный", "下一步": "следующий шаг", "问题": "вопрос", "风险": "риск",
    "进度": "прогресс", "计划": "план", "预算": "бюджет", "客户": "клиент", "项目": "проект",
    "团队": "команда", "产品": "продукт", "测试": "тест", "发布": "релиз", "我们需要": "нам нужно",
    "我需要": "мне нужно", "请": "пожалуйста", "我同意": "я согласен", "不同意": "не согласен",
    "明白了": "понятно", "今天": "сегодня", "明天": "завтра", "本周": "на этой неделе",
    "下周": "на следующей неделе", "完成": "завершить", "开始": "начать", "结束": "закончить",
    "大家": "все", "工作": "работа", "学习": "учёба", "生活": "жизнь", "时间": "время",
    "视频": "видео", "字幕": "субтитры", "翻译": "перевод", "语言": "язык", "中文": "китайский",
    "英语": "английский", "俄语": "русский", "最近怎么样": "как дела", "我很好": "у меня всё хорошо",
    "我累了": "я устал", "请稍等": "подождите минуту", "非常重要": "очень важно",
}
_LEX_ZH_ES = {
    "你好": "Hola", "大家好": "Hola a todos", "谢谢": "Gracias", "再见": "Adiós",
    "对不起": "Lo siento", "好的": "De acuerdo", "会议": "reunión", "问题": "pregunta",
    "计划": "plan", "团队": "equipo", "工作": "trabajo", "今天": "hoy", "明天": "mañana",
    "请": "por favor", "我同意": "estoy de acuerdo", "我很好": "estoy bien", "我累了": "estoy cansado",
    "非常重要": "muy importante", "最近怎么样": "¿cómo estás?", "视频": "vídeo", "字幕": "subtítulos",
}
_LEX_ZH_FR = {
    "你好": "Bonjour", "大家好": "Bonjour à tous", "谢谢": "Merci", "再见": "Au revoir",
    "对不起": "Désolé", "好的": "D'accord", "会议": "réunion", "问题": "question",
    "计划": "plan", "团队": "équipe", "工作": "travail", "今天": "aujourd'hui", "明天": "demain",
    "请": "s'il vous plaît", "我同意": "je suis d'accord", "我很好": "je vais bien",
    "我累了": "je suis fatigué", "非常重要": "très important", "最近怎么样": "comment ça va",
    "视频": "vidéo", "字幕": "sous-titres",
}
_LEX_ZH_DE = {
    "你好": "Hallo", "大家好": "Hallo zusammen", "谢谢": "Danke", "再见": "Auf Wiedersehen",
    "对不起": "Entschuldigung", "好的": "Okay", "会议": "Besprechung", "问题": "Frage",
    "计划": "Plan", "团队": "Team", "工作": "Arbeit", "今天": "heute", "明天": "morgen",
    "请": "bitte", "我同意": "ich stimme zu", "我很好": "mir geht es gut", "我累了": "ich bin müde",
    "非常重要": "sehr wichtig", "最近怎么样": "wie geht es dir", "视频": "Video", "字幕": "Untertitel",
}
_LEX_ZH_JA = {
    "你好": "こんにちは", "大家好": "皆さんこんにちは", "谢谢": "ありがとう", "再见": "さようなら",
    "对不起": "ごめんなさい", "好的": "わかりました", "会议": "会議", "问题": "質問",
    "计划": "計画", "团队": "チーム", "工作": "仕事", "今天": "今日", "明天": "明日",
    "请": "お願いします", "我同意": "賛成です", "我很好": "元気です", "我累了": "疲れました",
    "非常重要": "とても重要", "视频": "動画", "字幕": "字幕",
}
_LEX_ZH_KO = {
    "你好": "안녕하세요", "大家好": "여러분 안녕하세요", "谢谢": "감사합니다", "再见": "안녕히 가세요",
    "对不起": "죄송합니다", "好的": "알겠습니다", "会议": "회의", "问题": "질문", "计划": "계획",
    "团队": "팀", "工作": "일", "今天": "오늘", "明天": "내일", "请": "부탁합니다",
    "我同意": "동의합니다", "我很好": "잘 지내요", "我累了": "피곤해요", "非常重要": "매우 중요",
    "视频": "영상", "字幕": "자막",
}

_LANG_CODES = {
    "zh": "zh-cn", "zh-cn": "zh-cn", "zh-hans": "zh-cn", "chinese": "zh-cn", "中文": "zh-cn",
    "en": "en", "en-us": "en", "en-gb": "en", "english": "en", "英语": "en",
    "ru": "ru", "russian": "ru", "俄语": "ru", "ru-ru": "ru",
    "es": "es", "spanish": "es", "fr": "fr", "french": "fr", "de": "de", "german": "de",
    "ja": "ja", "japanese": "ja", "ko": "ko", "korean": "ko",
}


def norm_lang(lang: Optional[str], default: str = "en") -> str:
    if not lang:
        return default
    s = str(lang).strip().lower().replace("_", "-")
    if s in _LANG_CODES:
        return _LANG_CODES[s]
    base = s.split("-")[0]
    return _LANG_CODES.get(base, base)


def _detect_lang(text: str) -> str:
    s = str(text or "")
    if re.search(r"[\u4e00-\u9fff]", s):
        return "zh-cn"
    if re.search(r"[\u0400-\u04FF]", s):
        return "ru"
    if re.search(r"[\u3040-\u30ff]", s):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", s):
        return "ko"
    return "en"


def _lex_for(src: str, dst: str) -> dict[str, str]:
    src, dst = norm_lang(src), norm_lang(dst)
    if src == dst:
        return {}
    if src == "zh-cn":
        return {"en": _LEX_ZH_EN, "ru": _LEX_ZH_RU, "es": _LEX_ZH_ES, "fr": _LEX_ZH_FR,
                "de": _LEX_ZH_DE, "ja": _LEX_ZH_JA, "ko": _LEX_ZH_KO}.get(dst, {})
    if dst == "zh-cn" and src == "en":
        return _LEX_EN_ZH
    # 其它方向经英文/中文桥接（靠反向表）
    return {}


class SelfPhraseTranslator:
    """自研短语级翻译器：最长短语优先替换；未覆盖部分原样保留并标记 coverage。"""

    name = "amika-self-phrase-translator"

    def translate(self, text: str, target_lang: str, source_lang: Optional[str] = None) -> dict:
        raw = str(text or "")
        s = raw.strip()
        if not s:
            return {"ok": True, "text": "", "engine": self.name, "translated": True, "coverage": 1.0,
                    "source_lang": norm_lang(source_lang) if source_lang else "unknown",
                    "target_lang": norm_lang(target_lang)}
        src = norm_lang(source_lang) if source_lang else _detect_lang(s)
        dst = norm_lang(target_lang)
        if src == dst:
            return {"ok": True, "text": raw, "engine": self.name, "translated": True, "coverage": 1.0,
                    "source_lang": src, "target_lang": dst, "passthrough": True}
        lex = _lex_for(src, dst)
        out = raw
        hit_chars = 0
        if lex:
            # 英文需要词边界、不区分大小写；中日韩按子串
            if src == "en":
                keys = sorted(lex.keys(), key=len, reverse=True)
                for k in keys:
                    pat = re.compile(r"(?<![A-Za-z])" + re.escape(k) + r"(?![A-Za-z])", re.I)
                    def repl(m, val=lex[k]):
                        return val
                    new, n = pat.subn(repl, out)
                    if n:
                        hit_chars += len(k) * n
                        out = new
            else:
                keys = sorted(lex.keys(), key=len, reverse=True)
                for k in keys:
                    if k in out:
                        hit_chars += len(k) * out.count(k)
                        out = out.replace(k, lex[k])
        total = max(1, len(re.sub(r"\s+", "", s)))
        cov = min(1.0, hit_chars / total) if hit_chars else 0.0
        # 对中文句子做轻度规范：替换后英文单词间补空格
        if dst != "zh-cn" and src == "zh-cn":
            out = re.sub(r"(?<=[A-Za-z])(?=[\u4e00-\u9fff])", " ", out)
            out = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z])", " ", out)
        return {"ok": True, "text": out.strip(), "engine": self.name, "translated": bool(hit_chars),
                "coverage": round(cov, 3), "source_lang": src, "target_lang": dst,
                "passthrough": not bool(hit_chars)}


# --------------------------------------------------------------------------- 字幕格式
def _ts(sec: float, sep: str = ",") -> str:
    if sec < 0:
        sec = 0.0
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _parse_ts(s: str) -> float:
    m = re.match(r"\s*(\d+):(\d+):(\d+)[,.](\d+)\s*", str(s))
    if not m:
        return 0.0
    h, mi, se, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(se) + int(ms[:3].ljust(3, "0")) / 1000.0


def build_srt(cues: Iterable[dict]) -> str:
    lines: list[str] = []
    for i, c in enumerate(cues, 1):
        text = str(c.get("text") or "").strip()
        lines += [str(i), f"{_ts(float(c.get('start', 0)))} --> {_ts(float(c.get('end', 0)))}", text, ""]
    return "\n".join(lines).rstrip() + ("\n" if lines else "")


def build_vtt(cues: Iterable[dict]) -> str:
    lines = ["WEBVTT", ""]
    for c in cues:
        lines += [f"{_ts(float(c.get('start', 0)), '.')} --> {_ts(float(c.get('end', 0)), '.')}",
                  str(c.get("text") or "").strip(), ""]
    return "\n".join(lines).rstrip() + "\n"


def build_ass(cues: Iterable[dict], *, width: int = 1280, height: int = 720,
              font: str = "Arial", font_size: int = 42) -> str:
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font},{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,1,2,30,30,40,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    def ass_ts(sec: float) -> str:
        cs = max(0, int(round(float(sec) * 100)))
        h, cs = divmod(cs, 360000)
        m, cs = divmod(cs, 6000)
        s, cs = divmod(cs, 100)
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"
    for c in cues:
        txt = str(c.get("text") or "").replace("\n", "\\N")
        head.append(f"Dialogue: 0,{ass_ts(c.get('start', 0))},{ass_ts(c.get('end', 0))},Default,,0,0,0,,{txt}")
    return "\n".join(head) + "\n"


def parse_srt(content: str) -> list[dict]:
    s = str(content or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", s.strip())
    cues: list[dict] = []
    for b in blocks:
        lines = [ln for ln in b.split("\n") if ln.strip()]
        if not lines:
            continue
        ti = None
        for i, ln in enumerate(lines):
            if "-->" in ln:
                ti = i
                break
        if ti is None:
            continue
        left, right = lines[ti].split("-->", 1)
        right = right.strip().split(" ")[0]
        text = "\n".join(lines[ti + 1:]).strip()
        cues.append({"start": _parse_ts(left), "end": _parse_ts(right), "text": text})
    return cues


def shift_cues(cues: Iterable[dict], delta: float) -> list[dict]:
    return [{**c, "start": max(0.0, float(c.get("start", 0)) + delta),
             "end": max(0.0, float(c.get("end", 0)) + delta)} for c in cues]


def merge_cues(cues: Iterable[dict], *, max_chars: int = 42, max_gap: float = 0.6) -> list[dict]:
    out: list[dict] = []
    for c in cues:
        text = str(c.get("text") or "").strip()
        if not text:
            continue
        st, en = float(c.get("start", 0)), float(c.get("end", 0))
        if out and (st - float(out[-1]["end"])) <= max_gap and \
                len(str(out[-1]["text"]) + " " + text) <= max_chars:
            out[-1]["text"] = str(out[-1]["text"]) + " " + text
            out[-1]["end"] = en
        else:
            out.append({"start": st, "end": en, "text": text})
    return out


def translate_cues(cues: Iterable[dict], target_lang: str, source_lang: Optional[str] = None,
                   *, translator: Optional[SelfPhraseTranslator] = None) -> tuple[list[dict], dict]:
    tr = translator or SelfPhraseTranslator()
    out: list[dict] = []
    covs: list[float] = []
    for c in cues:
        r = tr.translate(str(c.get("text") or ""), target_lang, source_lang=source_lang)
        out.append({"start": float(c.get("start", 0)), "end": float(c.get("end", 0)),
                    "text": r["text"], "source": str(c.get("text") or ""),
                    "translated": r["translated"], "coverage": r["coverage"]})
        covs.append(float(r["coverage"]))
    avg = round(sum(covs) / len(covs), 3) if covs else 0.0
    return out, {"ok": True, "engine": tr.name, "cues": len(out),
                 "translated_cues": sum(1 for c in out if c["translated"]),
                 "avg_coverage": avg, "target_lang": norm_lang(target_lang)}


def translate_srt_file(path: str | Path, out_path: Optional[str | Path], target_lang: str,
                       source_lang: Optional[str] = None, *, fmt: Optional[str] = None) -> dict:
    p = Path(path)
    cues = parse_srt(p.read_text(encoding="utf-8", errors="ignore"))
    tr_cues, meta = translate_cues(cues, target_lang, source_lang)
    fmt = (fmt or (Path(out_path).suffix.lower().lstrip(".") if out_path else "srt")).lower()
    content = build_ass(tr_cues) if fmt == "ass" else (build_vtt(tr_cues) if fmt == "vtt" else build_srt(tr_cues))
    op = Path(out_path) if out_path else p.with_name(p.stem + f".{norm_lang(target_lang)}.{fmt}")
    op.parent.mkdir(parents=True, exist_ok=True)
    op.write_text(content, encoding="utf-8-sig" if fmt == "ass" else "utf-8")
    return {**meta, "ok": True, "out": str(op), "format": fmt, "cue_count": len(tr_cues)}


# --------------------------------------------------------------------------- 会议
_STOP = set("的 了 和 是 在 我 你 他 她 它 我们 你们 他们 这 那 就 也 都 还 要 把 被 与 及 或 而 但 很 会 能 有 没 一个 这个 那个 然后 就是 关于 进行 一下 the a an and or of to in on for is are was were be been it this that with as at by from we you they i he she".split())
_ACTION_HINTS = ("需要", "负责", "完成", "跟进", "提交", "安排", "确认", "对接", "准备", "处理", "决定", "截止",
                 "next step", "action", "todo", "to-do", "owner", "deadline", "follow up", "need to", "must", "should", "assign")
_DECISION_HINTS = ("决定", "结论", "确定", "通过", "批准", "同意", "定下来", "最终", "decide", "decided", "conclusion", "agree", "approved")
_RISK_HINTS = ("风险", "延期", "阻塞", "问题", "担心", "不够", "失败", "risk", "block", "delay", "concern", "issue")
_QUESTION_HINTS = ("？", "?", "吗", "是否", "怎么", "如何", "为什么", "what", "how", "why", "when", "who", "?")


def split_sentences(text: str) -> list[str]:
    s = str(text or "").replace("\r", "\n")
    parts = re.split(r"(?<=[。！？!?；;.\n])\s*", s)
    out: list[str] = []
    for p in parts:
        p = re.sub(r"\s+", " ", p).strip().strip("。；; ")
        if len(p) >= 2:
            out.append(p)
    return out


def _keywords(text: str) -> dict[str, int]:
    freq: dict[str, int] = {}
    for w in re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", text.lower()):
        if w not in _STOP:
            freq[w] = freq.get(w, 0) + 1
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in (2, 3, 4):
            for i in range(0, max(0, len(seg) - n + 1)):
                w = seg[i:i + n]
                if w not in _STOP:
                    freq[w] = freq.get(w, 0) + 1
    return freq


class SelfMeeting:
    """自研会议对象：记录发言段落，生成结构化纪要与待办。"""

    name = "amika-self-meeting"

    def __init__(self, title: str = "未命名会议", *, started_at: Optional[float] = None):
        self.title = str(title or "未命名会议")
        self.started_at = float(started_at if started_at is not None else time.time())
        self.segments: list[dict] = []
        self.notes: list[str] = []

    def add_segment(self, text: str, *, start: Optional[float] = None, end: Optional[float] = None,
                    speaker: str = "说话人") -> dict:
        t = str(text or "").strip()
        if not t:
            raise ValueError("会议发言内容为空")
        last_end = float(self.segments[-1].get("end", 0.0)) if self.segments else 0.0
        st = float(start) if start is not None else last_end
        en = float(end) if end is not None else st + max(1.0, min(15.0, len(t) * 0.12))
        seg = {"start": round(st, 3), "end": round(en, 3), "speaker": str(speaker or "说话人"), "text": t}
        self.segments.append(seg)
        return seg

    def add_transcript(self, text: str, *, speaker: str = "说话人") -> list[dict]:
        added = []
        for s in split_sentences(text):
            added.append(self.add_segment(s, speaker=speaker))
        return added

    def add_note(self, note: str) -> None:
        n = str(note or "").strip()
        if n:
            self.notes.append(n)

    def _all_text(self) -> str:
        return "\n".join(s["text"] for s in self.segments)

    def participants(self) -> list[str]:
        seen: list[str] = []
        for s in self.segments:
            sp = s.get("speaker") or "说话人"
            if sp not in seen:
                seen.append(sp)
        return seen

    def summarize(self, *, max_points: int = 4) -> dict:
        text = "\n".join([s["text"] for s in self.segments] + self.notes)
        sentences: list[tuple[int, str]] = []
        for i, s in enumerate(self.segments):
            for sub in split_sentences(s["text"]) or [s["text"]]:
                sentences.append((i, sub))
        for n in self.notes:
            for sub in split_sentences(n) or [n]:
                sentences.append((len(self.segments), sub))
        if not sentences:
            return {"ok": True, "title": self.title, "summary": "", "key_points": [], "decisions": [],
                    "action_items": [], "risks": [], "questions": [], "participants": [],
                    "keywords": [], "segments": 0, "duration": 0.0, "engine": self.name}
        kw = _keywords(text)
        # 只保留像词的候选（长度>=2，频次>1或长度>=3）
        terms = {k: v for k, v in kw.items() if len(k) >= 2 and (v > 1 or len(k) >= 3)}
        top_terms = sorted(terms.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))[:8]

        scored: list[tuple[float, int, str]] = []
        for pos, (idx, s) in enumerate(sentences):
            score = 0.0
            for term, f in top_terms:
                if term in s.lower():
                    score += 1.0 + min(3.0, f * 0.2)
            low = s.lower()
            if any(h in low for h in _ACTION_HINTS) or any(h in s for h in _ACTION_HINTS):
                score += 2.5
            if any(h in low for h in _DECISION_HINTS) or any(h in s for h in _DECISION_HINTS):
                score += 2.0
            if re.search(r"\d", s):
                score += 0.8
            if len(s) < 6:
                score -= 1.0
            # 稍偏向前半段（会议开头常给主题）
            score += max(0.0, 0.6 - pos * 0.02)
            scored.append((score, pos, s))
        top = sorted(scored, key=lambda t: (-t[0], t[1]))[:max(1, int(max_points))]
        key_points = [s for _, _, s in sorted(top, key=lambda t: t[1])]
        decisions = [s for _, s in sentences if any(h in s.lower() for h in _DECISION_HINTS) or any(h in s for h in _DECISION_HINTS)]
        action_items = [s for _, s in sentences if any(h in s.lower() for h in _ACTION_HINTS) or any(h in s for h in _ACTION_HINTS)]
        risks = [s for _, s in sentences if any(h in s.lower() for h in _RISK_HINTS) or any(h in s for h in _RISK_HINTS)]
        questions = [s for _, s in sentences if any(h in s for h in _QUESTION_HINTS) or any(h in s.lower() for h in _QUESTION_HINTS)]
        # 去重保序
        def uniq(xs: list[str]) -> list[str]:
            out, seen = [], set()
            for x in xs:
                if x not in seen:
                    seen.add(x)
                    out.append(x)
            return out
        decisions, action_items, risks, questions = uniq(decisions)[:6], uniq(action_items)[:8], uniq(risks)[:6], uniq(questions)[:6]
        summary = "。".join(key_points).strip()
        dur = max((s["end"] for s in self.segments), default=0.0) - min((s["start"] for s in self.segments), default=0.0)
        return {"ok": True, "title": self.title, "engine": self.name,
                "summary": summary, "key_points": key_points, "decisions": decisions,
                "action_items": action_items, "risks": risks, "questions": questions,
                "participants": self.participants(), "keywords": [k for k, _ in top_terms],
                "segments": len(self.segments), "duration": round(max(0.0, dur), 2),
                "started_at": self.started_at}

    def to_dict(self) -> dict:
        return {"ok": True, "engine": self.name, "title": self.title, "started_at": self.started_at,
                "segments": list(self.segments), "notes": list(self.notes), "minutes": self.summarize()}

    def to_markdown(self) -> str:
        m = self.summarize()
        lines = [f"# {self.title}", "", f"> 自研会议纪要 · {m['engine']} · 发言 {m['segments']} 段 · 时长约 {m['duration']} 秒", ""]
        if m["participants"]:
            lines += ["**参与者**：" + "、".join(m["participants"]), ""]
        lines += ["## 摘要", "", m["summary"] or "（无内容）", "", "## 关键要点", ""]
        lines += [f"- {x}" for x in m["key_points"]] or ["- （无）"]
        lines += ["", "## 决策结论", ""] + ([f"- {x}" for x in m["decisions"]] or ["- （无）"])
        lines += ["", "## 待办事项", ""] + ([f"- [ ] {x}" for x in m["action_items"]] or ["- （无）"])
        if m["risks"]:
            lines += ["", "## 风险提示", ""] + [f"- {x}" for x in m["risks"]]
        if m["questions"]:
            lines += ["", "## 待确认问题", ""] + [f"- {x}" for x in m["questions"]]
        if self.segments:
            lines += ["", "## 逐段记录", ""]
            for s in self.segments:
                lines.append(f"- `{_ts(s['start'])[:8]}` **{s['speaker']}**：{s['text']}")
        return "\n".join(lines) + "\n"

    def save(self, out_dir: str | Path, *, formats: tuple[str, ...] = ("md", "json", "srt")) -> dict:
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        base = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", self.title).strip("_") or "meeting"
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(self.started_at))
        stem = f"{base}_{stamp}"
        files: dict[str, str] = {}
        if "md" in formats:
            p = d / f"{stem}.md"; p.write_text(self.to_markdown(), encoding="utf-8"); files["md"] = str(p)
        if "json" in formats:
            p = d / f"{stem}.json"; p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"); files["json"] = str(p)
        if "srt" in formats:
            p = d / f"{stem}.srt"; p.write_text(build_srt(self.segments), encoding="utf-8"); files["srt"] = str(p)
        if "txt" in formats:
            p = d / f"{stem}.txt"; p.write_text(self._all_text(), encoding="utf-8"); files["txt"] = str(p)
        return {"ok": True, "dir": str(d), "files": files, "minutes": self.summarize()}

    def ingest_wav(self, wav_path: str | os.PathLike, *, superbody=None, speaker: str = "说话人",
                   max_segments: int = 200) -> dict:
        """用自研 VAD + 自研 ASR 把 WAV 转成带时间轴发言并加入会议。"""
        from .selfmodel.audio_vad import EnergyVad, read_wav_pcm16
        p = Path(wav_path)
        if not p.is_file():
            raise FileNotFoundError(f"音频不存在：{p}")
        if superbody is None:
            from .superbody import SuperMultimodal
            superbody = SuperMultimodal()
        rate, pcm = read_wav_pcm16(p)
        vad = EnergyVad(threshold=0.012, min_speech_ms=250, min_silence_ms=350)
        segs = vad.segments(pcm, sample_rate=rate)
        added = []
        with tempfile.TemporaryDirectory() as td:
            for i, (a, b) in enumerate(segs[:max_segments]):
                i0, i1 = int(a * rate) * 2, int(b * rate) * 2
                tp = Path(td) / f"seg_{i}.wav"
                with wave.open(str(tp), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                    w.writeframes(pcm[i0:i1])
                got = superbody.transcribe(tp)
                txt = str(got.get("text") or "").strip()
                if got.get("ok") and txt:
                    added.append(self.add_segment(txt, start=a, end=b, speaker=speaker))
        return {"ok": True, "engine": self.name, "segments_added": len(added), "vad_segments": len(segs),
                "speaker": speaker}


def meeting_minutes_from_text(text: str, title: str = "会议纪要") -> dict:
    mt = SelfMeeting(title)
    mt.add_transcript(text)
    out = mt.summarize()
    out["markdown"] = mt.to_markdown()
    return out


# --------------------------------------------------------------------------- 视频字幕同传流水线
class LiveSubtitleSession:
    """流式字幕会话：逐段输入原文/起止时间，实时翻译并生成 SRT 片段/事件。"""

    name = "amika-live-subtitles"

    def __init__(self, target_lang: str = "zh-CN", source_lang: Optional[str] = None,
                 *, on_cue: Optional[Callable[[dict], None]] = None,
                 translator: Optional[SelfPhraseTranslator] = None):
        self.target_lang = norm_lang(target_lang, "zh-cn")
        self.source_lang = norm_lang(source_lang) if source_lang else None
        self.translator = translator or SelfPhraseTranslator()
        self.on_cue = on_cue
        self.cues: list[dict] = []

    def feed(self, text: str, start: float, end: float) -> dict:
        r = self.translator.translate(text, self.target_lang, self.source_lang)
        cue = {"start": float(start), "end": float(end), "text": r["text"], "source": str(text or ""),
               "translated": r["translated"], "coverage": r["coverage"]}
        self.cues.append(cue)
        if self.on_cue is not None:
            try:
                self.on_cue(cue)
            except Exception:
                pass
        return cue

    def srt(self) -> str:
        return build_srt(self.cues)

    def vtt(self) -> str:
        return build_vtt(self.cues)

    def save(self, path: str | Path, fmt: Optional[str] = None) -> dict:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        f = (fmt or p.suffix.lstrip(".") or "srt").lower()
        if f == "vtt":
            content = build_vtt(self.cues)
        elif f == "ass":
            content = build_ass(self.cues)
        else:
            content = build_srt(self.cues)
        p.write_text(content, encoding="utf-8-sig" if f == "ass" else "utf-8")
        return {"ok": True, "out": str(p), "format": f, "cues": len(self.cues)}


def subtitles_from_wav(wav_path: str | os.PathLike, out_path: Optional[str | Path] = None,
                       target_lang: str = "zh-CN", source_lang: Optional[str] = None,
                       *, superbody=None, max_segments: int = 200) -> dict:
    """WAV → 自研 VAD 分段 → 自研 ASR → 自研短语翻译 → SRT/VTT。"""
    from .selfmodel.audio_vad import EnergyVad, read_wav_pcm16
    p = Path(wav_path)
    if not p.is_file():
        raise FileNotFoundError(f"音频不存在：{p}")
    if superbody is None:
        from .superbody import SuperMultimodal
        superbody = SuperMultimodal()
    rate, pcm = read_wav_pcm16(p)
    vad = EnergyVad(threshold=0.012, min_speech_ms=250, min_silence_ms=350)
    segs = vad.segments(pcm, sample_rate=rate)
    sess = LiveSubtitleSession(target_lang=target_lang, source_lang=source_lang)
    with tempfile.TemporaryDirectory() as td:
        for i, (a, b) in enumerate(segs[:max_segments]):
            tp = Path(td) / f"seg_{i}.wav"
            with wave.open(str(tp), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
                w.writeframes(pcm[int(a * rate) * 2:int(b * rate) * 2])
            got = superbody.transcribe(tp)
            txt = str(got.get("text") or "").strip()
            if got.get("ok") and txt:
                sess.feed(txt, a, b)
    if out_path is None:
        out_path = p.with_suffix(".srt")
    saved = sess.save(out_path)
    return {"ok": True, "engine": sess.name, "translator": sess.translator.name, "audio": str(p),
            "vad_segments": len(segs), "cues": len(sess.cues), "out": saved["out"],
            "format": saved["format"], "subtitle_cues": sess.cues}


def media_status() -> dict:
    return {"ok": True, "version": MEDIA_VERSION, "engine": SelfMeeting.name,
            "subtitle_engine": LiveSubtitleSession.name, "translator": SelfPhraseTranslator.name,
            "subtitle_formats": ["srt", "vtt", "ass"], "external_dependencies": [],
            "translation_languages": ["zh-cn", "en", "ru", "es", "fr", "de", "ja", "ko"],
            "boundary": "会议摘要为抽取式规则算法；翻译为常用口语短语表，未覆盖内容标记 translated=false；视频画面需先提取音频或提供字幕文件"}


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Amika 自研会议与视频字幕同传")
    sub = ap.add_subparsers(dest="action", required=True)
    m = sub.add_parser("meeting"); m.add_argument("--title", default="会议纪要"); m.add_argument("--text", default=""); m.add_argument("--out", default=None)
    m.add_argument("--wav", default=None); m.add_argument("--json", action="store_true")
    t = sub.add_parser("translate-srt"); t.add_argument("input"); t.add_argument("--out", default=None)
    t.add_argument("--target", default="en"); t.add_argument("--source", default=None); t.add_argument("--format", default=None)
    w = sub.add_parser("wav-srt"); w.add_argument("input"); w.add_argument("--out", default=None)
    w.add_argument("--target", default="zh-CN"); w.add_argument("--source", default=None)
    sub.add_parser("status")
    args = ap.parse_args(argv)
    if args.action == "meeting":
        mt = SelfMeeting(args.title)
        if args.wav:
            mt.ingest_wav(args.wav)
        if args.text:
            mt.add_transcript(args.text)
        if args.out:
            res = mt.save(args.out)
        else:
            res = mt.to_dict()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if (getattr(args, "json", False) or not args.out) else mt.to_markdown())
        return 0
    if args.action == "translate-srt":
        print(json.dumps(translate_srt_file(args.input, args.out, args.target, args.source, fmt=args.format), ensure_ascii=False, indent=2))
        return 0
    if args.action == "wav-srt":
        print(json.dumps(subtitles_from_wav(args.input, args.out, args.target, args.source), ensure_ascii=False, indent=2, default=str))
        return 0
    print(json.dumps(media_status(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())