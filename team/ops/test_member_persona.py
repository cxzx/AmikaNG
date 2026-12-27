"""成员性格测试：29 人各有性格、标签不撞车、情绪振幅由性格决定。

跑法（Windows）：
    python -m pytest team\ops\test_member_persona.py -q
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

TEAM = Path(__file__).resolve().parents[1]
if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


@pytest.fixture()
def persona(tmp_path, monkeypatch):
    monkeypatch.setenv("AMIKA_MOOD_DIR", str(tmp_path / "emotions"))
    import persona as ps
    importlib.reload(ps)
    yield ps
    importlib.reload(ps)


def _roster_ids() -> list[str]:
    raw = json.loads((TEAM / "roster.json").read_text(encoding="utf-8"))
    ms = raw if isinstance(raw, list) else raw.get("members", [])
    return [str(m["id"]) for m in ms if isinstance(m, dict) and m.get("id")]


def test_every_member_has_persona(persona):
    missing = [m for m in _roster_ids() if m not in persona.P]
    assert not missing, f"这些人还没有性格：{missing}"
    assert len(persona.P) == len(_roster_ids())


def test_tags_are_individual(persona):
    tags = [p["tags"] for p in persona.P.values()]
    assert len(set(tags)) == len(tags), "性格标签不能抄同一套"


def test_scores_in_range_and_spread(persona):
    ns = []
    for mid in persona.P:
        s = persona.scores(mid)
        for k, v in s.items():
            assert 0.0 <= v <= 1.0, f"{mid} 的 {k} 越界"
        ns.append(s["n"])
    assert max(ns) - min(ns) >= 0.2, "情绪敏感度必须拉开差距，不能人人一样"
    assert 0.5 <= persona.swing("bailu") <= 2.0


def test_prompt_block_covers_required(persona):
    for mid in persona.P:
        blk = persona.prompt_block(mid)
        assert "你的性格" in blk
        for kw in ("说话：", "长处：", "盲点", "喜欢：", "底线："):
            assert kw in blk, f"{mid} 缺 {kw}"
        assert "不改变事实与验收标准" in blk
        assert len(blk) < 700


def test_swing_feeds_mood(persona, monkeypatch, tmp_path):
    monkeypatch.setenv("AMIKA_MOOD_DIR", str(tmp_path / "emotions"))
    import importlib as il
    import mood
    il.reload(mood)
    # 敏感的人（N 高）同样的驳回，压力涨得更多
    hot = max(persona.P, key=lambda m: persona.P[m]["n"])
    cold = min(persona.P, key=lambda m: persona.P[m]["n"])
    mood.reset(hot)
    mood.reset(cold)
    h0, c0 = mood.load(hot)["s"], mood.load(cold)["s"]
    mood.feel(hot, "rejected", "T1")
    mood.feel(cold, "rejected", "T1")
    assert (mood.load(hot)["s"] - h0) > (mood.load(cold)["s"] - c0)
    il.reload(mood)