"""青龙（龙女）情绪状态机（clean-room 自研；开发方向对标华智冰项目的情感交互能力，实体仅为东方青龙）。

思想来源（只学概念、不复制源码）：
- 华智冰/小冰式虚拟人的情感交互与表情外显（公开报道：三种表情设计、情绪化创作条件）；
- 开源实时数字人产线的"idle 呼吸/打断/情绪驱动表情"工程思想（OpenAvatarChat/CyberVerse 等公开 README）。

模型：二维情绪空间 (valence 愉悦度, arousal 唤醒度) + 指数衰减回基线 + 事件脉冲 +
滞回离散标签（calm/happy/curious/sleepy/alert），输出表情/动作/语音韵律调制参数。
纯标准库实现，无外部依赖。
"""
from __future__ import annotations

import math
from typing import Dict, Optional

# 情绪原型 (valence, arousal)
PROTOTYPES: Dict[str, tuple] = {
    "calm": (0.15, 0.25),
    "happy": (0.80, 0.55),
    "curious": (0.45, 0.65),
    "sleepy": (0.10, -0.55),
    "alert": (-0.35, 0.80),
    "sad": (-0.55, -0.25),
}

# 六档情绪 → 表情 / 动作 / 韵律映射（动作名均在 live2d.ACTIONS 白名单内）
EMOTION_PROFILES: Dict[str, dict] = {
    "calm": {"expression": "neutral", "action": "idle",
             "voice": {"pitch": 0.0, "rate": 1.0, "breath": 0.05}},
    "happy": {"expression": "happy", "action": "wave",
              "voice": {"pitch": 2.2, "rate": 1.12, "breath": 0.04}},
    "curious": {"expression": "curious", "action": "look",
                "voice": {"pitch": 1.2, "rate": 1.08, "breath": 0.05}},
    "sleepy": {"expression": "sleepy", "action": "sleep",
               "voice": {"pitch": -2.0, "rate": 0.86, "breath": 0.16}},
    "alert": {"expression": "surprised", "action": "shake",
              "voice": {"pitch": 0.8, "rate": 1.16, "breath": 0.08}},
    "sad": {"expression": "sad", "action": "bow",
            "voice": {"pitch": -1.6, "rate": 0.90, "breath": 0.14}},
}

# 事件 → (dv, da) 脉冲方向
EVENTS: Dict[str, tuple] = {
    "pet": (0.55, 0.15),        # 摸头/互动
    "praise": (0.60, 0.25),     # 夸奖
    "success": (0.65, 0.35),    # 任务成功
    "talk": (0.20, 0.35),       # 用户说话/提问
    "question": (0.30, 0.45),   # 新问题→好奇
    "error": (-0.50, 0.45),     # 出错/被纠正→警觉
    "scold": (-0.60, 0.40),
    "idle": (-0.05, -0.45),     # 长时间无互动→困
    "sleep": (-0.05, -0.70),
    "wake": (0.10, 0.50),
}

BASELINE = (0.15, 0.25)


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(x)))


class EmotionState:
    """连续情绪状态 + 滞回标签 + 外显调制。"""

    def __init__(self, valence: float = BASELINE[0], arousal: float = BASELINE[1],
                 tau: float = 6.0, idle_after: float = 30.0) -> None:
        self.v = _clamp(valence)
        self.a = _clamp(arousal)
        self.tau = float(tau)
        self.idle_after = float(idle_after)
        self._label = "calm"
        self._last_event = 0.0
        self._clock = 0.0

    # ------------------------------------------------------------------ 状态更新
    def event(self, kind: str, intensity: float = 1.0) -> str:
        dv, da = EVENTS.get(kind, (0.0, 0.0))
        k = _clamp(intensity, 0.0, 2.0)
        self.v = _clamp(self.v + dv * k)
        self.a = _clamp(self.a + da * k)
        self._last_event = self._clock
        return self.label()

    def tick(self, dt: float) -> str:
        dt = max(0.0, float(dt))
        self._clock += dt
        decay = math.exp(-dt / max(0.1, self.tau))
        idle = self._clock - self._last_event > self.idle_after
        tv, ta = PROTOTYPES["sleepy"] if idle else BASELINE
        self.v = tv + (self.v - tv) * decay
        self.a = ta + (self.a - ta) * decay
        return self.label()

    def label(self) -> str:
        best, best_d = self._label, float("inf")
        for name, (pv, pa) in PROTOTYPES.items():
            d = math.hypot(self.v - pv, self.a - pa)
            if d < best_d:
                best, best_d = name, d
        cur_d = math.hypot(self.v - PROTOTYPES[self._label][0],
                           self.a - PROTOTYPES[self._label][1])
        # 滞回：新标签必须明显更近才切换，避免表情抖动
        if best != self._label and best_d < cur_d - 0.15:
            self._label = best
        return self._label

    # ------------------------------------------------------------------ 外显调制
    def expression(self) -> dict:
        v, a = self.v, self.a
        label = self.label()
        profile = EMOTION_PROFILES[label]
        pv = profile["voice"]
        return {
            "label": label,
            "valence": round(v, 4), "arousal": round(a, 4),
            "breath_rate": 1.6 * (1.0 + 0.35 * a),
            "breath_amp": 0.5 * (1.0 + 0.30 * a),
            "tail_rate": 1.1 * (1.0 + 0.50 * a),
            "tail_amp": 1.0 + 0.40 * max(0.0, v),
            "eye_open": _clamp(0.65 + 0.35 * a, 0.15, 1.0),
            "mouth_base": _clamp(0.15 + 0.10 * max(0.0, v), 0.05, 0.5),
            "expression": profile["expression"],
            "action": profile["action"],
            "voice": {
                "pitch": round(2.0 * v + 1.0 * a + 0.25 * pv["pitch"], 3),
                "rate": round((1.0 + 0.12 * a - 0.10 * max(0.0, -a)) * pv["rate"], 3),
                "breath": round(max(0.01, 0.05 + 0.10 * max(0.0, -v) + 0.5 * pv["breath"]), 3),
            },
        }

    def apply(self, snap: dict, now: float) -> dict:
        """把情绪调制写进渲染快照。

        兼容两套键：旧投屏快照（emotion/breath/tail/mouth_open）与
        Software3DRenderer 实际读取的 phase/state/expression/blink/mouth/action。
        """
        e = self.expression()
        lab = e["label"]
        out = dict(snap)
        out["emotion"] = lab
        out["breath"] = 0.5 + e["breath_amp"] * math.sin(now * e["breath_rate"])
        out["tail"] = e["tail_amp"] * math.sin(now * e["tail_rate"])
        out["mouth_open"] = max(0.0, e["mouth_base"] + 0.12 * math.sin(now * 2.2))
        out["eye_open"] = e["eye_open"]
        out["phase"] = now * (1.0 + 0.35 * self.a)
        out["state"] = {"curious": "listening", "alert": "thinking", "sad": "listening"}.get(lab, "idle")
        out["expression"] = e["expression"]
        out["blink"] = 0.8 if lab == "sleepy" else 0.0
        out["mouth"] = e["mouth_base"]
        if lab == "sleepy":
            out["action"] = "sleep"
        elif not out.get("action") or out.get("action") in ("idle", "sleep"):
            out["action"] = e["action"]
        return out

    def to_dict(self) -> dict:
        return {"v": self.v, "a": self.a, "label": self._label,
                "clock": self._clock, "last_event": self._last_event}

    @classmethod
    def from_dict(cls, d: dict) -> "EmotionState":
        s = cls(d.get("v", BASELINE[0]), d.get("a", BASELINE[1]))
        s._label = d.get("label", "calm")
        s._clock = float(d.get("clock", 0.0))
        s._last_event = float(d.get("last_event", 0.0))
        return s


__all__ = ["EmotionState", "PROTOTYPES", "EVENTS", "BASELINE"]