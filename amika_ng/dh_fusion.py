"""原 Live2D 桌面助手（3D 龙女）与自研数字人融合层（0.23.0）。

把自研数字人的角色、情绪推断、viseme 口型时间线接到桌面 Live2D/3D 助手
的 ``CompanionState`` / ``Live2DCompanion``：

* 回复文本 → 数字人状态（角色 / 情绪 / 口型）→ Live2D 表情、动作、气泡；
* 没有 TTS 包络驱动时，按 viseme 时间线自动驱动嘴型（``set_level``）；
* 真实 TTS 播放时由音频包络优先驱动口型，融合层自动让路；
* 角色切换（龙女 / 职业 / 精灵）保留原 Live2D 外观，同时切换语气、情绪倾向与问候语。

纯标准库、无 Win32 强依赖：仅在绑定真实 ``Live2DCompanion`` 时才会触达窗口线程。
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Optional

from . import digitalhuman as dh

# 数字人情绪 → Live2D 表情（live2d.EXPRESSIONS）
EMOTION_TO_EXPRESSION = {
    "neutral": "neutral",
    "happy": "happy",
    "sad": "sad",
    "angry": "angry",
    "surprised": "surprised",
    "shy": "happy",
    "thinking": "thinking",
}

# 数字人情绪 → 桌面动作（live2d.ACTIONS）
EMOTION_TO_ACTION = {
    "happy": "wave",
    "sad": "nod",
    "angry": "shake",
    "surprised": "jump",
    "shy": "shy",
    "thinking": "think",
}

# viseme → 嘴部张开幅度
VISEME_LEVEL = {
    "a": 1.0, "o": 0.92, "e": 0.72, "i": 0.55, "u": 0.42,
    "c": 0.62, "f": 0.35, "m": 0.18, "rest": 0.0,
}

DEFAULT_DURATION = 4.0
EXTERNAL_LEVEL_HOLD_S = 0.35

# 0.23.1：同一个艾米卡化身投射到所有界面（桌面 3D、Web/PWA、Tk 跨平台窗口、终端）
UNIFIED_SURFACES = (
    {"id": "desktop", "name": "Windows 桌面 3D 助手", "renderer": "live2d_3d / Software3DRenderer / GL3DRenderer"},
    {"id": "web", "name": "Web / PWA 数字人", "renderer": "webui Canvas + digitalhuman 角色库"},
    {"id": "tk", "name": "Linux / macOS / ARM Tk 窗口", "renderer": "crossui 数字人绘制"},
    {"id": "console", "name": "终端 / SSH / Termux", "renderer": "文本状态行"},
)

_CHAR_VERBS = r"(?:切换|换|换成|切换成|变成|变回|回到|改用|用|恢复成|恢复为|我要|想用|请用)"
_CHAR_ALIASES = (
    ("professional", r"职业(?:数字人|助手|形象|助理|风格|角色|模式)?|凌"),
    ("fairy", r"小精灵|露娜|精灵(?:形象|助手|角色|模式)?"),
    ("longnv", r"东方青龙|青龙|小龙女|龙女|艾米卡|默认(?:形象|角色|助手)?|龙女形象"),
)
_EMO_NATURAL = (
    ("neutral", r"别(?:难过|伤心|生气|惊讶|害羞)了?|冷静(?:一点|点|下来|一下)?|平静(?:一点|点|下来|一下)?|恢复(?:正常|平静|中性)(?:表情)?"),
    ("happy", r"笑一个|笑一笑|笑一下|露(?:个)?笑脸|(?:表现|显得|看起来).{0,4}(?:开心|高兴|快乐)|(?:切换|换|变成|来点|要).{0,4}(?:开心|高兴|快乐)|(?:开心|高兴|快乐)(?:一点|点|一下|起来)"),
    ("sad", r"(?:表现|显得|看起来).{0,4}(?:难过|伤心|悲伤)|(?:切换|换|变成|来点).{0,4}(?:难过|伤心|悲伤)|(?:难过|伤心)(?:一点|点|一下)"),
    ("angry", r"(?:表现|显得|看起来).{0,4}(?:生气|愤怒)|(?:切换|换|变成|来点).{0,4}(?:生气|愤怒)|生气(?:一点|点|一下|起来)"),
    ("surprised", r"(?:表现|显得|看起来).{0,4}(?:惊讶|吃惊)|(?:切换|换|变成|来点).{0,4}(?:惊讶|吃惊)|(?:惊讶|吃惊)(?:一点|点|一下)"),
    ("shy", r"害羞(?:一点|点|一下|起来)?|脸红(?:一点|点|一下)?|(?:表现|显得).{0,4}害羞"),
    ("thinking", r"(?:表现|显得|看起来).{0,4}思考|(?:切换|换|变成|来点).{0,4}思考|思考(?:一下|状|模式|吧)"),
)
_STATUS_RE = re.compile(r"(?:融合状态|融合得怎么样|融合进度|数字人状态|化身状态|(?:现在|当前).{0,4}(?:是|用的|是什么|是哪个)?(?:什么|哪个)?(?:形象|角色|化身)|你是谁(?:呀|啊|呢)?$|你是什么(?:形象|角色))")


def parse_natural_avatar_command(text: str) -> Optional[dict]:
    """0.23.1：把「融合」做成自然语言内置能力，而不是只能敲斜杠命令。

    返回 ``{"intent": "character"|"emotion"|"status", ...}``；不匹配返回 None。
    只在句首/整句有明显指令语气时触发，避免把普通聊天误判成控制。
    """
    raw = str(text or "").strip()
    if not raw or raw.startswith("/"):
        return None
    low = raw.lower()
    if _STATUS_RE.search(raw):
        return {"intent": "status"}
    for direction in (True, False):
        for cid, alias in _CHAR_ALIASES:
            if direction:
                pat = _CHAR_VERBS + r"[^，。！？\n]{0,8}?" + alias
            else:
                pat = alias + r"[^，。！？\n]{0,3}?" + _CHAR_VERBS
            if re.search(pat, raw):
                # 排除「用职业...做什么」这类明显不是换形象的长问句
                if len(raw) <= 24 or any(k in raw for k in ("切换", "换", "变成", "变回", "回到", "我要", "请用")):
                    return {"intent": "character", "character": cid}
    # 创作类请求不劫持成表情控制（例如「帮我写一段开心一点的文案」）
    if any(k in raw for k in ("写", "生成", "画", "翻译", "文案", "文章", "句子", "故事", "报告", "邮件", "代码", "编程", "的话")):
        return None
    for emo, pat in _EMO_NATURAL:
        if re.search(pat, raw):
            return {"intent": "emotion", "emotion": emo}
    return None


def unified_avatar_manifest(config: Optional[dict] = None) -> dict:
    """同一化身的全端融合清单（WebAPI / CLI / Tk 共用）。"""
    ch = dh.get_character(None, config)
    return {
        "ok": True,
        "engine": "unified-avatar",
        "unified": True,
        "identity": "艾米卡 · 东方青龙真人感小龙女（同一角色库 / 同一情绪与口型状态机 / 全端一致外观）",
        "character": ch,
        "characters": dh.list_characters(),
        "surfaces": [dict(x) for x in UNIFIED_SURFACES],
        "appearance_source": "amika_ng.digitalhuman.CHARACTERS",
        "natural_language": True,
        "commands": ["/数字人", "/数字人 切换 <角色>", "/数字人 表情 <情绪>", "/数字人 动作 <动作>", "/数字人 说 <文本>", "/数字人 状态"],
        "examples": ["换成职业形象", "回到小龙女", "笑一个", "害羞一下", "融合状态"],
    }


def resolve_character(key: str) -> Optional[dict]:
    """按角色 id / 中文名 / 标题片段解析角色；找不到返回 None。"""
    k = str(key or "").strip().lower()
    if not k:
        return None
    for cid, ch in dh.CHARACTERS.items():
        if k == cid or k == str(ch.get("name", "")).lower():
            return dict(ch)
    for cid, ch in dh.CHARACTERS.items():
        if k in cid or k in str(ch.get("name", "")).lower() or k in str(ch.get("title", "")).lower() \
                or k in str(ch.get("style", "")).lower():
            return dict(ch)
    return None


class DigitalHumanFusion:
    """数字人 ↔ Live2D 桌面助手的双向状态桥。"""

    ENGINE = "live2d-desktop+digitalhuman"

    def __init__(self, config: Optional[dict] = None, *, state: Any = None, companion: Any = None):
        self.config = config if isinstance(config, dict) else {}
        self.companion = companion
        self.state = state if state is not None else getattr(companion, "state", None)
        self.character = dh.get_character(config=self.config)
        self.emotion = "neutral"
        self.dh_state: dict = dh.build_state(self.character, speaking=False, config=self.config)
        self._lock = threading.RLock()
        self._speaking = False
        self._speech_t = 0.0
        self._speech_duration = 0.0
        self._frames: list[float] = []
        self._frame_dur = 0.0
        self._external_level_at = 0.0
        self._applying = False
        self.stats = {"replies": 0, "character_switches": 0, "viseme_frames": 0,
                      "external_takeovers": 0}

    # ------------------------------------------------------------------ 基础信息
    @property
    def enabled(self) -> bool:
        return self.state is not None

    @property
    def speaking(self) -> bool:
        return self._speaking

    def _cfg(self) -> dict:
        f = self.config.get("fusion")
        return f if isinstance(f, dict) else {}

    # ------------------------------------------------------------------ 表情 / 动作
    def set_expression(self, emotion: str) -> bool:
        emo = str(emotion or "").strip().lower()
        if emo not in dh.EMOTIONS:
            return False
        with self._lock:
            self.emotion = emo
            expr = EMOTION_TO_EXPRESSION.get(emo, "neutral")
            if self.state is not None:
                try:
                    self.state.set_expression(expr)
                except Exception:
                    pass
            self.dh_state = dh.build_state(self.character, emotion=emo,
                                           speaking=self._speaking, config=self.config)
        return True

    def do_action(self, action: str, duration: Optional[float] = None) -> bool:
        if self.state is None:
            return False
        try:
            return bool(self.state.do_action(action, duration))
        except Exception:
            return False

    def set_character(self, key: str) -> Optional[dict]:
        ch = resolve_character(key)
        if ch is None:
            return None
        with self._lock:
            self.character = ch
            ui = self.config.get("ui")
            if not isinstance(ui, dict):
                ui = {}
                self.config["ui"] = ui
            ui["character"] = ch["id"]
            self.dh_state = dh.build_state(ch, emotion=self.emotion,
                                           speaking=self._speaking, config=self.config)
            self.stats["character_switches"] += 1
        return dict(ch)

    # ------------------------------------------------------------------ 说话 / 口型
    def note_external_level(self, level: float) -> None:
        """真实 TTS 包络驱动口型时调用：融合层让路，避免抢嘴型。"""
        try:
            lv = float(level or 0.0)
        except Exception:
            lv = 0.0
        self._external_level_at = time.monotonic()
        if self.state is not None:
            try:
                self.state.set_level(lv)
            except Exception:
                pass
        if lv > 0.01 and self._speaking:
            self._speaking = False
            self.stats["external_takeovers"] += 1

    def _level_for(self, viseme: str) -> float:
        return VISEME_LEVEL.get(str(viseme or "rest").lower(), 0.5)

    def apply_speech(self, text: str, *, duration: Optional[float] = None, source: str = "",
                     already_said: bool = False, auto_action: Optional[bool] = None) -> dict:
        """处理一句回复/台词：情绪 → 表情/动作 + 口型时间线 + 气泡。"""
        raw = str(text or "").strip()
        with self._lock:
            if not raw:
                self._speaking = False
                self._frames = []
                return self.snapshot(include_state=False)
            st = dh.build_state(self.character, text=raw, speaking=True, config=self.config)
            self.dh_state = st
            emo = str(st.get("emotion") or "neutral")
            self.emotion = emo
            expr = EMOTION_TO_EXPRESSION.get(emo, "neutral")
            dur = max(0.4, float(duration or DEFAULT_DURATION))
            visemes = list(st.get("visemes") or ["rest"])
            frames = [self._level_for(v) for v in visemes]
            lip_dur = float(st.get("duration_ms") or 0) / 1000.0
            speech_dur = lip_dur if lip_dur > 0 else max(0.4, len(frames) * 0.12)
            speech_dur = max(0.3, min(speech_dur, dur))
            self._frames = frames
            self._frame_dur = speech_dur / max(1, len(frames))
            self._speech_t = 0.0
            self._speech_duration = speech_dur
            self._speaking = True
            self._applying = True
            try:
                if self.state is not None:
                    try:
                        self.state.set_expression(expr)
                        self.state.set_state("speaking")
                    except Exception:
                        pass
                if not already_said and self.state is not None:
                    try:
                        self.state.say(raw, duration=dur, source=source)
                    except Exception:
                        pass
                want_action = self._cfg().get("auto_actions", True) if auto_action is None else auto_action
                act = EMOTION_TO_ACTION.get(emo)
                if want_action and act and self.state is not None:
                    cur = getattr(self.state, "action", "idle")
                    if cur in ("idle", "", None):
                        try:
                            self.state.do_action(act)
                        except Exception:
                            pass
            finally:
                self._applying = False
            self.stats["replies"] += 1
            return self.snapshot(include_state=False)

    # ------------------------------------------------------------------ 每帧推进
    def tick(self, dt: float) -> dict:
        """渲染器每帧调用：按时间线驱动嘴型；TTS 接管时跳过。"""
        if not self._speaking or self.state is None:
            return self.snapshot(include_state=False)
        try:
            step = max(0.0, min(0.25, float(dt or 0.0)))
        except Exception:
            step = 0.0
        with self._lock:
            if not self._speaking:
                return self.snapshot(include_state=False)
            self._speech_t += step
            # 真实 TTS 包络正在驱动时让路
            if time.monotonic() - self._external_level_at < EXTERNAL_LEVEL_HOLD_S:
                return self.snapshot(include_state=False)
            frames = self._frames
            if not frames or self._frame_dur <= 0:
                self._speaking = False
                self._finish_speaking()
                return self.snapshot(include_state=False)
            if self._speech_t >= self._speech_duration:
                self._speaking = False
                self._finish_speaking()
            else:
                idx = int(self._speech_t / self._frame_dur)
                idx = max(0, min(len(frames) - 1, idx))
                try:
                    self.state.set_level(frames[idx])
                    self.stats["viseme_frames"] += 1
                except Exception:
                    pass
            return self.snapshot(include_state=False)

    def _finish_speaking(self) -> None:
        try:
            self.state.set_level(0.0)
        except Exception:
            pass
        try:
            if getattr(self.state, "state", "") == "speaking":
                self.state.set_state("idle")
        except Exception:
            pass

    # ------------------------------------------------------------------ 自然语言融合控制
    def handle_natural_language(self, text: str) -> Optional[dict]:
        """自然语言直接控制融合化身；不匹配返回 None。"""
        cmd = parse_natural_avatar_command(text)
        if not cmd:
            return None
        intent = cmd.get("intent")
        if intent == "character":
            ch = self.set_character(cmd.get("character") or "")
            if ch is None:
                return {"ok": False, "kind": "avatar", "intent": "character",
                        "text": "没有找到这个角色；可用：龙女/艾米卡、职业助手/凌、小精灵/露娜。"}
            greeting = str(ch.get("greeting") or f"我是{ch.get('name')}～")
            with self._lock:
                self.apply_speech(greeting, duration=5.0, source="avatar")
            return {"ok": True, "kind": "avatar", "intent": "character", "character": ch,
                    "text": f"已融合切换：{ch['name']}（{ch['id']}）— {ch['style']}。\n{greeting}"}
        if intent == "emotion":
            emo = str(cmd.get("emotion") or "neutral")
            ok = self.set_expression(emo)
            label = dh.EMOTION_LABELS.get(emo, emo)
            return {"ok": ok, "kind": "avatar", "intent": "emotion", "emotion": emo,
                    "text": f"表情已融合为「{label}」，桌面、Web 与数字人同步。" if ok else "表情不可用。"}
        if intent == "status":
            return {"ok": True, "kind": "avatar", "intent": "status", "text": self.status_line()}
        return None

    def manifest(self) -> dict:
        """当前融合实例的全端清单（给 /api/avatar、状态查询使用）。"""
        m = unified_avatar_manifest(self.config)
        m["character"] = dict(self.character)
        m["current"] = dict(self.character)
        m["stats"] = dict(self.stats)
        return m

    # ------------------------------------------------------------------ 快照
    def snapshot(self, *, include_state: bool = True) -> dict:
        live = None
        if include_state and self.state is not None and hasattr(self.state, "snapshot"):
            try:
                live = self.state.snapshot()
            except Exception:
                live = None
        ch = self.character
        out = {
            "enabled": self.enabled,
            "engine": self.ENGINE,
            "character": {"id": ch.get("id"), "name": ch.get("name"), "title": ch.get("title"),
                          "style": ch.get("style"), "accent": ch.get("accent")},
            "emotion": self.emotion,
            "emotion_label": dh.EMOTION_LABELS.get(self.emotion, self.emotion),
            "speaking": self._speaking,
            "progress": round(min(1.0, self._speech_t / self._speech_duration), 3)
            if self._speech_duration > 0 else 0.0,
            "stats": dict(self.stats),
        }
        if live is not None:
            out["live2d"] = live
        return out

    def status_line(self) -> str:
        sn = self.snapshot(include_state=False)
        ch = sn["character"]
        return (f"同一化身 · 全端融合（数字人↔Live2D 融合）：{ch.get('name')}（{ch.get('id')}，{ch.get('title')}）"
                f"｜情绪 {sn['emotion_label']}｜正在说话：{'是' if sn['speaking'] else '否'}"
                f"｜已融合回复 {sn['stats']['replies']} 条｜覆盖桌面/Web/Tk/终端")