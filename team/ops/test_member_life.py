"""成员人物设定（出生/籍贯/经历/性情由来）测试。

跑法（Windows）：
    python -m pytest team\ops\test_member_life.py -q
"""

from __future__ import annotations

import datetime as dt
import importlib
import os
import sys
from pathlib import Path

import pytest

TEAM = Path(__file__).resolve().parents[1]
if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


@pytest.fixture()
def life(tmp_path, monkeypatch):
    monkeypatch.setenv("AMIKA_MOOD_DIR", str(tmp_path / "emotions"))
    monkeypatch.setenv("AMIKA_BIO_DIR", str(tmp_path / "bios"))
    import mood
    import life as lf
    importlib.reload(mood)
    importlib.reload(lf)
    yield lf
    importlib.reload(mood)
    importlib.reload(lf)


def _roster_ids() -> list[str]:
    import json
    raw = json.loads((TEAM / "roster.json").read_text(encoding="utf-8"))
    ms = raw if isinstance(raw, list) else raw.get("members", [])
    return [str(m["id"]) for m in ms if isinstance(m, dict) and m.get("id")]


def test_every_member_has_life(life):
    missing = [m for m in _roster_ids() if m not in life.SEEDS]
    assert not missing, f"这些人还没有出生与经历：{missing}"
    assert len(life.SEEDS) == len(_roster_ids())


def test_birth_dates_unique_and_reasonable(life):
    born = [s["born"] for s in life.SEEDS.values()]
    assert len(set(born)) == len(born), "出生日期不能撞车"
    for mid in life.SEEDS:
        ages = life.age(mid)
        assert 20 <= ages <= 45, f"{mid} 年龄不合理：{ages}"
        assert life.birth(mid) < dt.date.today()


def test_everyone_has_gender_and_age(life):
    for mid in life.SEEDS:
        assert life.gender(mid) in ("男", "女"), f"{mid} 性别缺失或不合法"
        assert life.age(mid) >= 20
        md = life.bio_markdown(mid)
        assert f"，{life.gender(mid)}，今年" in md
    genders = {life.gender(m) for m in life.SEEDS}
    assert genders == {"男", "女"}, "两性都要有，不能全是同一性别"
    female = [m for m in life.SEEDS if life.gender(m) == "女"]
    assert 8 <= len(female) <= 12, f"女性比例失衡：{len(female)}"
    # 女成员人物志里不出现「他」指代自己
    for mid in female:
        for line in life.bio_markdown(mid).splitlines():
            assert "他" not in line, f"{mid} 代词不一致：{line[:40]}"


def test_bio_has_required_sections(life, tmp_path):
    for mid in life.SEEDS:
        md = life.bio_markdown(mid)
        for sec in ("## 一、出生", "## 二、家庭", "## 三、成长", "## 四、求学",
                    "## 五、工作历程", "## 六、人际关系", "## 七、低谷", "## 八、转折与选择",
                    "## 九、这些经历留下了什么（感受）", "## 十、为什么在青龙",
                    "## 十一、身形与喜好", "## 十二、日常与私人物件",
                    "## 十三、性情由来", "## 十四、往后想做的事"):
            assert sec in md, f"{mid} 缺 {sec}"
        assert life.SEEDS[mid]["city"] in md
        p = life.write_bio(mid)
        assert p.exists() and p.stat().st_size > 900


def test_body_measures_and_preferences(life):
    """身高、鞋码、喜好必须人人有，而且要符合性别与常识区间。"""
    for mid in life.SEEDS:
        b = life.body(mid)
        g = life.gender(mid)
        lo, hi = (155, 175) if g == "女" else (165, 190)
        assert lo <= b["h"] <= hi, f"{mid}({g}) 身高 {b['h']} 不合理"
        slo, shi = (34, 40) if g == "女" else (39, 46)
        assert slo <= b["shoe"] <= shi, f"{mid}({g}) 鞋码 {b['shoe']} 不合理"
        for k in ("food", "hobby", "dislike"):
            assert b.get(k) and len(b[k]) >= 4, f"{mid} 的 {k} 太单薄"
        md = life.bio_markdown(mid)
        assert "## 十一、身形与喜好" in md
        assert f"身高 {b['h']} cm，鞋码 {b['shoe']} 码" in md
        assert b["hobby"] in md and b["dislike"] in md
    # 身高与鞋码不能人人一样
    assert len({life.body(m)["h"] for m in life.SEEDS}) >= 8
    assert len({life.body(m)["shoe"] for m in life.SEEDS}) >= 4


def test_life_arc_covers_events_choices_feelings(life):
    """人生经历必须是「事件+选择+感受」的完整弧线，不是几个标签。"""
    for mid in life.SEEDS:
        a = life.arc(mid)
        for k in ("work", "people", "low", "feel", "future"):
            assert a.get(k) and len(a[k]) >= 20, f"{mid} 的 {k} 太单薄"
        # 工作历程必须带年份，才算「经历」而不是形容
        import re as _re
        assert len(_re.findall(r"(19|20)\d{2}", a["work"])) >= 2, f"{mid} 的工作历程年份太少"
        # 低谷要具体（有事件、有代价），感受要是自己的话
        assert len(a["low"]) >= 30 and len(a["feel"]) >= 15


def test_brief_and_prompt_are_short(life):
    for mid in life.SEEDS:
        b = life.brief(mid)
        assert "\n" not in b and len(b) < 220
        pb = life.prompt_block(mid)
        assert "你从哪来" in pb and len(pb) < 500
        assert "不能当交付证据" in pb


def test_birthday_check_once_per_day(life):
    mid = next(iter(life.SEEDS))
    b = life.birth(mid)
    today = dt.date(dt.date.today().year, b.month, b.day)
    assert life.birthdays(today) and mid in life.birthdays(today)
    assert life.birthday_check(mid, today) is True
    assert life.birthday_check(mid, today) is False, "同一天只加一次"
    other = dt.date(today.year, (b.month % 12) + 1, 1)
    assert life.birthday_check(mid, other) is False


def test_life_explains_temperament(life):
    import mood
    for mid in life.SEEDS:
        line = life.SEEDS[mid]["line"]
        arch = mood.ARCHETYPES[mood.archetype_of(mid)]["label"]
        md = life.bio_markdown(mid)
        assert arch in md, "人物志必须写明性情归属"
        assert len(line) >= 10