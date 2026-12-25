"""T235 冲突仲裁的公开接口测试：只验证 arbiter 的可观察裁决结果。"""
from experiments.memory_conflict_arbitration import (
    Decision,
    MemoryClaim,
    arbitrate,
)


def _claim(text, subject="用户住址", value="上海", updated_at=None, source="inferred", confidence=0.5):
    return MemoryClaim(text=text, subject=subject, value=value, updated_at=updated_at,
                       source=source, confidence=confidence)


def test_identical_value_is_kept_without_conflict():
    old = _claim("用户住在上海", value="上海")
    new = _claim("用户住址是上海", value="上海")
    r = arbitrate(old, new)
    assert r.decision is Decision.KEEP


def test_newer_timestamp_replaces_older_value():
    old = _claim("用户住在上海", value="上海", updated_at=100)
    new = _claim("用户搬到北京", value="北京", updated_at=200)
    r = arbitrate(old, new)
    assert r.decision is Decision.REPLACE
    assert r.winner.value == "北京"


def test_explicit_source_beats_inferred_without_timestamps():
    old = _claim("用户可能住上海", value="上海", source="inferred", confidence=0.6)
    new = _claim("用户明确说住北京", value="北京", source="user_explicit", confidence=0.6)
    r = arbitrate(old, new)
    assert r.decision is Decision.REPLACE
    assert r.winner.value == "北京"


def test_uncomparable_inferred_claims_require_confirmation():
    old = _claim("用户住上海", value="上海", source="inferred", confidence=0.7)
    new = _claim("用户住深圳", value="深圳", source="inferred", confidence=0.7)
    r = arbitrate(old, new)
    assert r.decision is Decision.CONFIRM
    assert r.winner is None


def test_same_timestamp_different_values_coexist():
    old = _claim("用户住上海", value="上海", updated_at=150)
    new = _claim("用户住杭州", value="杭州", updated_at=150)
    r = arbitrate(old, new)
    assert r.decision is Decision.COEXIST
