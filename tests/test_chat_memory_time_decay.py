"""T407：时间衰减重排——默认关闭保持旧排序，启用后近期记忆优先。"""
import time
from pathlib import Path

from amika_ng.chat_memory import ChatMemory


def _mk(cfg_chat=None):
    cfg = {"chat": cfg_chat or {}}
    return ChatMemory(cfg, Path("."))


def _hit(created_at, cover_text="alpha beta gamma", vec=0.1):
    return {"title": "", "content": cover_text, "vector_score": vec, "created_at": created_at}


def test_disabled_keeps_semantic_order():
    m = _mk()
    assert m.decay_enabled is False
    old = {"title": "", "content": "alpha beta gamma", "vector_score": 0.1, "created_at": "2000-01-01"}
    recent = {"title": "", "content": "alpha", "vector_score": 0.1, "created_at": "2026-12-25"}
    q = {"alpha", "beta", "gamma"}
    # 纯语义：旧记忆覆盖度更高应得分更高，衰减关闭不改变这一点
    assert m._score(q, old) > m._score(q, recent)
    # 衰减因子恒为 1
    assert m._time_factor("garbage") == 1.0


def test_enabled_boosts_recent():
    m = _mk({"time_decay": {"enabled": True, "half_life_days": 7, "weight": 0.4}})
    assert m.decay_enabled is True
    q = {"alpha", "beta", "gamma"}
    old = _hit("2000-01-01")
    recent = _hit(time.strftime("%Y-%m-%d %H:%M:%S"))
    s_old, s_recent = m._score(q, old), m._score(q, recent)
    assert s_recent > 0.4  # 近期记忆拿到衰减满额权重
    # 同内容、近期 >= 老记忆（语义相同，只剩时间差）
    same_old, same_recent = _hit("2000-01-01"), _hit("2026-12-25")
    assert m._score(q, same_recent) > m._score(q, same_old)


def test_parse_ts_compat():
    m = _mk({"time_decay": {"enabled": True}})
    assert m._parse_ts(1700000000) == 1700000000.0
    assert m._parse_ts("2026-12-20") is not None
    assert m._parse_ts(None) is None
    assert m._parse_ts("bad") is None
