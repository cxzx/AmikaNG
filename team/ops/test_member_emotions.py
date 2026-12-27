"""成员个人情绪（独人情绪）测试：每人有自己底子、事件驱动、时间回落、提示词个性化。

跑法（Windows）：
    python -m pytest team\ops\test_member_emotions.py -q
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

TEAM = Path(__file__).resolve().parents[1]
if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


@pytest.fixture()
def mood(tmp_path, monkeypatch):
    monkeypatch.setenv("AMIKA_MOOD_DIR", str(tmp_path / "emotions"))
    import mood as m
    importlib.reload(m)
    yield m
    importlib.reload(m)


def test_each_member_has_own_baseline(mood):
    ids = ["bailu", "moyan", "qinglan", "ninghui", "m19", "m27", "suwen"]
    sigs = {tuple(round(x, 4) for x in mood.baseline(i).values()) for i in ids}
    assert len(sigs) == len(ids), "不同成员必须有不同的情绪基线"
    # 同一成员多次取值稳定
    assert mood.baseline("bailu") == mood.baseline("bailu")


def test_events_move_state_and_persist(mood):
    before = dict(mood.load("bailu"))
    mood.feel("bailu", "rejected", "T999 审核驳回")
    mid = mood.load("bailu")
    assert mid["s"] > before["s"], "被打回压力应上升"
    assert mid["v"] < before["v"], "被打回心情应下降"
    mood.feel("bailu", "praise", "老板表扬")
    after = mood.load("bailu")
    assert after["v"] > mid["v"]
    # 落盘可读回
    p = mood.state_dir() / "bailu.json"
    assert p.exists() and json.loads(p.read_text(encoding="utf-8"))["id"] == "bailu"


def test_unknown_event_rejected(mood):
    with pytest.raises(SystemExit):
        mood.feel("bailu", "胡编事件")


def test_state_decays_back_to_baseline(mood):
    mood.feel("bailu", "criticism", "被批")
    st = mood.load("bailu")
    # 伪造 24 小时前的状态，应明显回落到基线附近
    raw = json.loads((mood.state_dir() / "bailu.json").read_text(encoding="utf-8"))
    raw["ts"] = time.time() - 24 * 3600
    (mood.state_dir() / "bailu.json").write_text(json.dumps(raw), encoding="utf-8")
    back = mood.load("bailu")
    base = mood.baseline("bailu")
    assert abs(back["v"] - base["v"]) < abs(st["v"] - base["v"]), "24h 后应更接近基线"


def test_prompt_block_is_per_member(mood):
    a = mood.prompt_block("bailu", "白露")
    b = mood.prompt_block("ninghui", "凝辉")
    assert a != b
    assert "白露" in a and "凝辉" in b
    assert "情绪只影响你的语气" in a  # 硬约束必须带上


def test_events_clipped(mood):
    for _ in range(50):
        mood.feel("bailu", "rejected")
    st = mood.load("bailu")
    assert -1.0 <= st["v"] <= 1.0 and 0.0 <= st["s"] <= 1.0


def test_note_after_maps_board_status(mood):
    mood.note_after("bailu", "done", "T1 落盘", 0, 0)
    ok_v = mood.load("bailu")["v"]
    mood.note_after("bailu", "blocked", "T2 两次驳回", 2, 2)
    bad = mood.load("bailu")
    assert bad["v"] < ok_v and bad["s"] > 0.0
    mood.note_after("bailu", "pending", "T3 超时", 0, 1)
    assert "timeout" in mood.load("bailu")["last"]


# ---- 情感层 --------------------------------------------------------------- #
def test_affect_baseline_differs_per_member(mood):
    ids = ["bailu", "moyan", "ninghui", "m27", "suwen"]
    sigs = {tuple(round(v, 4) for v in mood.affect_base(i).values()) for i in ids}
    assert len(sigs) == len(ids)


def test_affect_events_and_ledger(mood):
    before = mood.affect("bailu")
    mood.feel_affect("bailu", "praise", "老板夸证据干净")
    after = mood.affect("bailu")
    assert after["attach"] > before["attach"] and after["loyalty"] > before["loyalty"]
    assert any(x["event"] == "praise" for x in after["ledger"]), "值得记住的事要进情感账本"
    # 事务性事件不进账本
    mood.feel_affect("bailu", "meeting", "站会")
    assert not any(x["event"] == "meeting" for x in mood.affect("bailu")["ledger"])


def test_bonds_are_asymmetric_and_persisted(mood):
    mood.bond("bailu", "moyan", 0.1, "一起查过一次 diff")
    assert mood.trust("bailu", "moyan") > 0.5
    assert mood.trust("moyan", "bailu") == pytest.approx(0.5), "关系是各人各的，不自动对称"
    mood.bond("bailu", "moyan", 0.05)
    assert mood.trust("bailu", "moyan") > 0.55
    assert mood.bond("bailu", "bailu", 1) is None  # 自己不对自己记关系


def test_empathize_only_high_trust(mood):
    mood.bond("moyan", "bailu", 0.35)   # 墨岩高信任白露
    mood.bond("suwen", "bailu", -0.3)   # 溯文低信任白露
    s_before = mood.load("moyan")["s"]
    e_before = mood.load("suwen")["s"]
    n = mood.empathize("bailu", "T9 被驳回")
    assert n >= 1
    assert mood.load("moyan")["s"] > s_before, "信任的人被打回，会跟着上压力"
    assert mood.load("suwen")["s"] == pytest.approx(e_before)


def test_prompt_block_contains_affect(mood):
    blk = mood.prompt_block("bailu", "白露")
    assert "心里的底子" in blk
    assert "情绪只影响你的语气" in blk