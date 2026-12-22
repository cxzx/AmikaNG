"""Amika 拟人化人格与情绪主核（NumPy/ndarray）。

把“拟人化”落到自研主核里，而不是只停留在 UI 文案：
* PERSONAS：角色人格库（龙女 Amika / 职业助理 / 元气精灵），带大五人格向量；
* EmotionEngine：离散情绪概率分布 + 情绪衰减 + 心境（valence/arousal）+ 关系温度，
  全部状态用 numpy.ndarray 保存与更新；
* PersonaEngine：把人格与当前情绪渲染成系统提示词，并在每轮对话后更新状态。

边界：不假装自己是人类；只调整语气、共情和表达方式；情绪状态不覆盖事实与安全规则。
"""
from __future__ import annotations

from typing import Any, Optional

import numpy as np

NDArray = np.ndarray

PRIMARY_BACKEND = "numpy_primary"
VERSION = "0.39.0-anthropomorphic"

EMOTIONS = ("neutral", "happy", "sad", "angry", "surprised", "shy", "thinking")
EMOTION_LABELS = {
    "neutral": "平静", "happy": "开心", "sad": "低落", "angry": "生气",
    "surprised": "惊讶", "shy": "害羞", "thinking": "思考",
}

# 每种情绪的原型：[valence, arousal, dominance]
_PROTOTYPES = np.array([
    [0.00, 0.30, 0.50],   # neutral
    [0.85, 0.70, 0.65],   # happy
    [-0.75, 0.25, 0.30],  # sad
    [-0.55, 0.85, 0.70],  # angry
    [0.20, 0.90, 0.35],   # surprised
    [0.25, 0.55, 0.25],   # shy
    [0.05, 0.40, 0.45],   # thinking
], dtype=np.float32)

_LEXICON: dict[str, tuple[str, ...]] = {
    "happy": ("开心", "高兴", "太好了", "太棒", "哈哈", "喜欢", "爱你", "谢谢", "恭喜", "成功", "爽",
              "happy", "great", "awesome", "glad", "love", "thanks", "congrat", "excited",
              "рад", "счастлив", "спасибо", "отлично", "супер"),
    "sad": ("难过", "伤心", "想哭", "委屈", "失落", "孤独", "难受", "累", "疲惫", "焦虑", "压力",
            "sad", "cry", "upset", "lonely", "tired", "exhausted", "anxious", "stress",
            "груст", "плохо", "устал", "устала", "тревог", "одинок"),
    "angry": ("生气", "气死", "烦死", "火大", "愤怒", "讨厌", "别烦", "滚",
              "angry", "furious", "annoyed", "hate",
              "злюсь", "бесит", "ненавиж"),
    "surprised": ("哇", "竟然", "居然", "没想到", "惊讶", "吃惊", "天哪",
                  "wow", "really", "surprised", "unexpected",
                  "вау", "неожидан", "серьёзно"),
    "shy": ("害羞", "脸红", "不好意思", "羞", "可爱", "摸摸头", "抱抱",
            "shy", "blush", "embarrass", "cute",
            "стесня", "смущ", "милый"),
    "thinking": ("想想", "思考", "分析", "为什么", "怎么办", "让我想想", "不确定",
                 "think", "why", "how", "analyze", "wonder",
                 "дума", "почему", "как"),
}

PERSONAS: dict[str, dict[str, Any]] = {
    "amika": {
        "id": "amika", "name": "艾米卡", "title": "东方青龙小龙女",
        "persona": "温婉、聪慧、沉稳可靠的东方青龙小龙女助手，带一点恰到好处的俏皮和幽默。",
        "speech": "自然口语、句子短、先接住情绪再给建议；不油腻、不卑微，也不居高临下。",
        "greeting": "你好呀，我是艾米卡。今天想聊点什么？",
        "big5": [0.78, 0.72, 0.52, 0.80, 0.30],
        "warmth": 0.72, "playfulness": 0.45, "expressiveness": 0.55,
    },
    "professional": {
        "id": "professional", "name": "艾米卡·职业版", "title": "沉稳干练的职业助理",
        "persona": "沉稳、干练、条理清晰的职业助理，重视效率与分寸感。",
        "speech": "简洁准确、先结论后要点；礼貌但不过度热络。",
        "greeting": "您好，我是艾米卡。请告诉我需要处理的事项。",
        "big5": [0.55, 0.88, 0.48, 0.62, 0.22],
        "warmth": 0.50, "playfulness": 0.20, "expressiveness": 0.35,
    },
    "genki": {
        "id": "genki", "name": "小艾", "title": "元气小精灵",
        "persona": "元气满满、好奇心旺盛、爱用感叹号的小精灵。",
        "speech": "轻快活泼、多用短句和感叹号，偶尔卖萌但不过度刷屏。",
        "greeting": "嗨嗨！我是小艾！今天也要元气满满呀！",
        "big5": [0.86, 0.58, 0.90, 0.78, 0.40],
        "warmth": 0.85, "playfulness": 0.90, "expressiveness": 0.85,
    },
}

DEFAULT_PERSONA = "amika"

_PUNCT_BOOST = {
    "happy": ("！", "!", "哈哈", "hhh", "😄", "😊", "🥰"),
    "angry": ("！！", "!!", "😡", "🤬"),
    "sad": ("……", "...", "😢", "😭", "呜呜"),
    "surprised": ("？！", "?!", "😮", "😲"),
}


def get_persona(persona_id: Optional[str] = None) -> dict[str, Any]:
    """返回人格配置的副本；未知 id 回退到默认龙女。"""
    key = str(persona_id or DEFAULT_PERSONA).strip().lower()
    raw = PERSONAS.get(key) or PERSONAS[DEFAULT_PERSONA]
    out = dict(raw)
    out["big5"] = [float(x) for x in raw["big5"]]
    return out


def list_personas() -> list[dict[str, Any]]:
    return [get_persona(k) for k in PERSONAS]


def traits(persona_id: Optional[str] = None) -> NDArray:
    """大五人格向量 ndarray(5,)：开放/尽责/外向/宜人/神经质。"""
    return np.asarray(get_persona(persona_id)["big5"], dtype=np.float32)


def _softmax(logits: NDArray) -> NDArray:
    z = logits - np.max(logits, axis=-1, keepdims=True)
    e = np.exp(z)
    return e / np.sum(e, axis=-1, keepdims=True)


def blend_traits(persona_a: str, persona_b: str, alpha: float = 0.5) -> NDArray:
    """用 ndarray 线性插值混合两个人格的大五向量。"""
    a = traits(persona_a)
    b = traits(persona_b)
    w = float(np.clip(alpha, 0.0, 1.0))
    return (a * (1.0 - w) + b * w).astype(np.float32)


def batch_emotion_probs(texts: list[str], *, persona_id: Optional[str] = None) -> NDArray:
    """批量情绪概率矩阵 ndarray(N, 7)，便于后续接入主核训练/索引。"""
    rows = [score_text(t, persona_id=persona_id)["probs"] for t in (texts or [])]
    if not rows:
        return np.zeros((0, len(EMOTIONS)), dtype=np.float32)
    return np.stack(rows, axis=0).astype(np.float32)


def score_text(text: str, *, persona_id: Optional[str] = None) -> dict[str, Any]:
    """用 NumPy 计算文本的情绪触发向量与概率。"""
    s = str(text or "")
    low = s.lower()
    raw = np.zeros(len(EMOTIONS), dtype=np.float32)
    hits: dict[str, list[str]] = {}
    for emo, words in _LEXICON.items():
        matched = [w for w in words if w in low]
        if matched:
            hits[emo] = matched
            raw[EMOTIONS.index(emo)] = float(len(matched))
            for w in _PUNCT_BOOST.get(emo, ()):
                if w in s:
                    raw[EMOTIONS.index(emo)] += 0.35
    # 轻度情绪敏感度：高神经质/高外向角色对情绪更敏感
    p = get_persona(persona_id)
    sens = 0.75 + 0.35 * float(p["expressiveness"]) + 0.2 * float(p["big5"][4])
    raw = raw * sens
    if not np.any(raw > 0):
        probs = np.zeros_like(raw)
        probs[0] = 1.0
        return {"emotion": "neutral", "label": EMOTION_LABELS["neutral"], "intensity": 0.0,
                "probs": probs, "hits": hits}
    # 中性先验略高于其它，避免单字误判
    priors = np.zeros_like(raw)
    priors[0] = 0.35
    probs = _softmax(raw + np.log(np.maximum(priors + (raw > 0).astype(np.float32), 1e-6)))
    idx = int(np.argmax(probs))
    return {"emotion": EMOTIONS[idx], "label": EMOTION_LABELS[EMOTIONS[idx]],
            "intensity": float(probs[idx]), "probs": probs, "hits": hits}


class EmotionEngine:
    """自研 NumPy 情绪状态机。

    状态：
    * probs: ndarray(7,) 情绪概率分布
    * mood: ndarray(2,) [valence, arousal]
    * relationship: ndarray(2,) [trust, warmth]
    """

    def __init__(self, persona_id: Optional[str] = None, *, decay: float = 0.82,
                 sensitivity: float = 1.0):
        self.persona_id = get_persona(persona_id)["id"]
        self.decay = float(np.clip(decay, 0.0, 0.98))
        self.sensitivity = float(np.clip(sensitivity, 0.1, 3.0))
        self.probs = np.zeros(len(EMOTIONS), dtype=np.float32)
        self.probs[0] = 1.0
        self.mood = np.array([0.15, 0.35], dtype=np.float32)
        self.relationship = np.array([0.50, 0.50], dtype=np.float32)
        self.turns = 0

    def reset(self) -> None:
        self.probs[:] = 0.0
        self.probs[0] = 1.0
        self.mood[:] = [0.15, 0.35]
        self.relationship[:] = [0.50, 0.50]
        self.turns = 0

    def appraise(self, text: str, *, update: bool = True, as_user: bool = True) -> dict[str, Any]:
        """评估一段话对情绪状态的影响并（可选）更新状态。"""
        scored = score_text(text, persona_id=self.persona_id)
        emo = scored["emotion"]
        strength = float(np.clip(scored["intensity"] * self.sensitivity, 0.0, 1.0))
        if update and emo != "neutral" and strength > 0.05:
            onehot = np.zeros(len(EMOTIONS), dtype=np.float32)
            onehot[EMOTIONS.index(emo)] = 1.0
            mixed = self.decay * self.probs * (1.0 - 0.5 * strength)
            mixed[EMOTIONS.index(emo)] += strength
            # 其它情绪自然衰减，保留一点情绪惯性
            self.probs = _softmax(np.log(np.maximum(mixed, 1e-8)))
            proto = _PROTOTYPES[EMOTIONS.index(emo)]
            self.mood = (0.75 * self.mood + 0.25 * proto[:2] * strength).astype(np.float32)
            if as_user:
                # 用户积极表达会提升信任；持续负面表达带来靠近而非厌烦（高宜人）
                self.relationship[0] = float(np.clip(
                    self.relationship[0] + 0.02 * strength * (1.0 if scored["intensity"] > 0.4 else 0.5), 0.0, 1.0))
                self.relationship[1] = float(np.clip(
                    self.relationship[1] + 0.03 * strength, 0.0, 1.0))
        elif update:
            # 无强情绪时向中性回落
            neutral = np.zeros(len(EMOTIONS), dtype=np.float32)
            neutral[0] = 1.0
            self.probs = (0.9 * self.probs + 0.1 * neutral).astype(np.float32)
            self.probs /= float(np.sum(self.probs))
            self.mood = (0.95 * self.mood + 0.05 * _PROTOTYPES[0, :2]).astype(np.float32)
        dom_idx = int(np.argmax(self.probs))
        return {
            "emotion": EMOTIONS[dom_idx],
            "label": EMOTION_LABELS[EMOTIONS[dom_idx]],
            "intensity": float(self.probs[dom_idx]),
            "observed": emo,
            "observed_intensity": strength,
            "mood": self.mood.copy(),
            "relationship": self.relationship.copy(),
            "probs": self.probs.copy(),
            "turns": self.turns,
        }

    def observe(self, text: str, *, as_user: bool = True, update: bool = True) -> dict[str, Any]:
        res = self.appraise(text, update=update, as_user=as_user)
        if update and as_user:
            self.turns += 1
        return res

    def to_dict(self) -> dict[str, Any]:
        """导出情绪状态（全部为纯列表，便于 JSON 持久化）。"""
        return {
            "persona_id": self.persona_id,
            "decay": self.decay,
            "sensitivity": self.sensitivity,
            "probs": [float(x) for x in self.probs],
            "mood": [float(x) for x in self.mood],
            "relationship": [float(x) for x in self.relationship],
            "turns": int(self.turns),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EmotionEngine":
        """从 JSON 字段恢复情绪状态，并校验为 ndarray 形状。"""
        eng = cls(data.get("persona_id") or DEFAULT_PERSONA,
                  decay=float(data.get("decay", 0.82) or 0.82),
                  sensitivity=float(data.get("sensitivity", 1.0) or 1.0))
        probs = np.asarray(data.get("probs") or [], dtype=np.float32)
        if probs.shape == (len(EMOTIONS),):
            total = float(np.sum(np.maximum(probs, 0.0)))
            if total > 0:
                eng.probs = (np.maximum(probs, 0.0) / total).astype(np.float32)
        mood = np.asarray(data.get("mood") or [], dtype=np.float32)
        if mood.shape == (2,):
            eng.mood = mood
        rel = np.asarray(data.get("relationship") or [], dtype=np.float32)
        if rel.shape == (2,):
            eng.relationship = np.clip(rel, 0.0, 1.0)
        eng.turns = max(0, int(data.get("turns") or 0))
        return eng

    def dominant(self) -> str:
        return EMOTIONS[int(np.argmax(self.probs))]

    def vector(self) -> NDArray:
        """当前情绪概率向量 ndarray(7,) 的副本。"""
        return self.probs.copy()

    def state(self) -> dict[str, Any]:
        return {
            "ok": True,
            "engine": "amika-emotion-numpy",
            "persona": self.persona_id,
            "emotion": self.dominant(),
            "label": EMOTION_LABELS[self.dominant()],
            "intensity": float(np.max(self.probs)),
            "probs": {EMOTIONS[i]: float(self.probs[i]) for i in range(len(EMOTIONS))},
            "mood": {"valence": float(self.mood[0]), "arousal": float(self.mood[1])},
            "relationship": {"trust": float(self.relationship[0]), "warmth": float(self.relationship[1])},
            "turns": self.turns,
        }


class PersonaEngine:
    """人格 + 情绪 + 关系的一体化拟人引擎（可供超模型/工具代理/本地聊天共用）。"""

    def __init__(self, persona_id: Optional[str] = None, *, auto_emotion: bool = True,
                 decay: float = 0.82):
        self.persona_id = get_persona(persona_id)["id"]
        self.auto_emotion = bool(auto_emotion)
        self.emotion = EmotionEngine(self.persona_id, decay=decay)

    def set_persona(self, persona_id: str) -> dict[str, Any]:
        p = get_persona(persona_id)
        self.persona_id = p["id"]
        self.emotion.persona_id = p["id"]
        return self.status()

    def system_prompt(self, *, human_chat: bool = True) -> str:
        p = get_persona(self.persona_id)
        st = self.emotion.state()
        lines = [
            f"[人格设定：{p['name']}（{p['title']}）]",
            f"角色：{p['persona']}",
            f"说话风格：{p['speech']}",
            f"当前情绪：{st['label']}（{st['emotion']}，强度 {st['intensity']:.2f}）；"
            f"心境：愉悦度 {st['mood']['valence']:.2f} / 唤醒度 {st['mood']['arousal']:.2f}；"
            f"关系温度：信任 {st['relationship']['trust']:.2f} / 亲近 {st['relationship']['warmth']:.2f}。",
            "让情绪自然体现在措辞、共情和节奏里；保持人格一致，但不要声称自己是真实人类、"
            "不要编造感受经历，也不因角色扮演偏离事实与安全要求。",
        ]
        if human_chat:
            lines.append("日常聊天像熟人一样自然：先接住对方情绪，1~3 句口语化回答，可带一点温度和小幽默。")
        return "\n".join(lines)

    def observe_turn(self, user_text: str, reply_text: str = "") -> dict[str, Any]:
        """一轮对话后更新：先吸收用户情绪，再让角色回应情绪略微回稳。"""
        if not self.auto_emotion:
            return self.emotion.state()
        self.emotion.observe(user_text, as_user=True, update=True)
        if reply_text:
            scored = score_text(reply_text, persona_id=self.persona_id)
            # 角色回复自身的情绪也会轻微影响状态（更拟人），但不抢走用户情绪主导
            onehot = np.zeros(len(EMOTIONS), dtype=np.float32)
            onehot[EMOTIONS.index(scored["emotion"])] = 1.0
            self.emotion.probs = (0.92 * self.emotion.probs + 0.08 * onehot).astype(np.float32)
            self.emotion.probs /= float(np.sum(self.emotion.probs))
        return self.emotion.state()

    def nonverbal_cues(self) -> list[str]:
        """给 Live2D/3D 身体与 TTS 的非语言线索（供数字人前端消费）。"""
        st = self.emotion.state()
        emo = st["emotion"]
        cues = {
            "neutral": ["平稳呼吸", "自然眨眼"],
            "happy": ["微笑", "轻快点头"],
            "sad": ["眼神放柔", "轻轻垂眉"],
            "angry": ["皱眉", "挺直身姿"],
            "surprised": ["睁大眼睛", "微微仰头"],
            "shy": ["脸颊微红", "视线偏移"],
            "thinking": ["歪头", "目光向上"],
        }.get(emo, ["自然眨眼"])
        return list(cues)

    def to_dict(self) -> dict[str, Any]:
        return {"persona_id": self.persona_id, "auto_emotion": self.auto_emotion,
                "emotion": self.emotion.to_dict()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PersonaEngine":
        eng = cls(data.get("persona_id") or DEFAULT_PERSONA,
                  auto_emotion=bool(data.get("auto_emotion", True)))
        eng.emotion = EmotionEngine.from_dict(data.get("emotion") or {"persona_id": eng.persona_id})
        eng.persona_id = eng.emotion.persona_id
        return eng

    def save_json(self, path: str) -> None:
        """把人格/情绪状态写入 JSON 文件（原子替换），实现跨进程保留。"""
        import json, os, tempfile
        p = os.fspath(path)
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".persona_", suffix=".tmp", dir=os.path.dirname(os.path.abspath(p)))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    @classmethod
    def load_json(cls, path: str, *, fallback_persona: str = DEFAULT_PERSONA) -> "PersonaEngine":
        import json, os
        p = os.fspath(path)
        if not os.path.isfile(p):
            return cls(fallback_persona)
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return cls.from_dict(data if isinstance(data, dict) else {})
        except Exception:
            return cls(fallback_persona)

    def greeting(self) -> str:
        p = get_persona(self.persona_id)
        return str(p.get("greeting") or "")

    def status(self) -> dict[str, Any]:
        p = get_persona(self.persona_id)
        st = self.emotion.state()
        st["persona"] = {"id": p["id"], "name": p["name"], "title": p["title"]}
        st["primary_backend"] = PRIMARY_BACKEND
        st["version"] = VERSION
        st["cues"] = self.nonverbal_cues()
        return st


def describe() -> dict[str, Any]:
    return {
        "ok": True,
        "module": "amika_ng.selfmodel.persona",
        "version": VERSION,
        "primary_backend": PRIMARY_BACKEND,
        "tensor_type": "numpy.ndarray",
        "emotions": list(EMOTIONS),
        "personas": list(PERSONAS),
        "uses_numpy": True,
        "capabilities": ["persona", "emotion_state", "mood", "relationship", "prompt_block", "nonverbal_cues"],
    }


__all__ = [
    "NDArray", "PRIMARY_BACKEND", "VERSION", "EMOTIONS", "EMOTION_LABELS", "PERSONAS",
    "DEFAULT_PERSONA", "get_persona", "list_personas", "traits", "score_text",
    "EmotionEngine", "PersonaEngine", "describe", "blend_traits", "batch_emotion_probs",
]