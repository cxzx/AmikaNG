"""青龙情绪状态机 + 渲染接线测试（clean-room 自研）。"""
from __future__ import annotations

import math

from amika_ng.pet_emotion import EmotionState, PROTOTYPES, EMOTION_PROFILES
from amika_ng.live2d import ACTIONS
from amika_ng.presence_cast import AvatarRenderer


def test_event_labels_and_hysteresis():
    s = EmotionState()
    assert s.label() == "calm"
    for _ in range(3):
        s.event("pet")
    assert s.label() == "happy"
    # 滞回：单次弱事件不应立刻翻标签
    before = s.label()
    s.event("idle", 0.2)
    assert s.label() == before
    for _ in range(6):
        s.event("error")
    assert s.label() == "alert"


def test_idle_drift_sleepy_and_tick_decay():
    s = EmotionState(idle_after=1.0)
    s.event("talk")
    for _ in range(40):
        s.tick(1.0)
    assert s.label() == "sleepy"
    s.event("wake")
    s.idle_after = 1000.0  # 唤醒后不再犯困，验证衰减回基线
    for _ in range(30):
        s.tick(1.0)
    assert abs(s.v - 0.15) < 0.1 and abs(s.a - 0.25) < 0.15


def test_expression_ranges_and_voice():
    s = EmotionState()
    s.event("success", 1.5)
    e = s.expression()
    assert 0.15 <= e["eye_open"] <= 1.0
    assert e["breath_rate"] > 1.6 and e["tail_rate"] > 1.1
    assert set(e["voice"]) == {"pitch", "rate", "breath"}
    assert e["voice"]["rate"] > 1.0
    s2 = EmotionState()
    for _ in range(4):
        s2.event("sleep")
    e2 = s2.expression()
    assert e2["voice"]["rate"] < 1.0 and e2["eye_open"] < 0.65


def test_apply_snap_modulates():
    s = EmotionState()
    s.event("pet")
    snap = {"emotion": "calm", "breath": 0.5, "tail": 0.0, "mouth_open": 0.15}
    out = s.apply(snap, 1.0)
    assert out["emotion"] == "happy"
    assert out["breath"] != 0.5 and "eye_open" in out
    assert snap["emotion"] == "calm"  # 不修改原快照


def test_serializer_roundtrip():
    s = EmotionState()
    s.event("question")
    s.tick(2.0)
    s2 = EmotionState.from_dict(s.to_dict())
    assert s2.label() == s.label()
    assert abs(s2.v - s.v) < 1e-9


def test_six_emotion_profiles_map_expression_action_prosody():
    assert len(PROTOTYPES) == 6
    assert set(PROTOTYPES) == set(EMOTION_PROFILES) == {"calm", "happy", "curious", "sleepy", "alert", "sad"}
    for label, profile in EMOTION_PROFILES.items():
        assert profile["expression"]
        assert profile["action"] in ACTIONS, (label, profile["action"])
        assert set(profile["voice"]) == {"pitch", "rate", "breath"}
    s = EmotionState(valence=-0.55, arousal=-0.25)
    assert s.label() == "sad"
    e = s.expression()
    assert e["expression"] == "sad" and e["action"] == "bow"
    out = s.apply({"emotion": "calm", "action": "idle"}, 1.0)
    assert out["expression"] == "sad" and out["action"] == "bow"


def test_renderer_emotion_wiring():
    r = AvatarRenderer(width=96, height=128, detail="low")
    a = r.render_rgb_frame(1.0)
    st = EmotionState()
    st.event("pet")
    r.set_emotion_state(st)
    r._last = None
    b = r.render_rgb_frame(1.0)
    assert isinstance(a, bytes) and isinstance(b, bytes) and a != b
    r.set_emotion_state(None)
    r._last = None
    c = r.render_rgb_frame(1.0)
    assert c == a