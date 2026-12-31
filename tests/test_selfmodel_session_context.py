"""session_context 单元测试：会话事件压缩、状态前缀隔离与显式跨会话共享（纯标准库）。"""
from __future__ import annotations

import json

import pytest

from amika_ng.selfmodel import session_context as sc


def _events(n: int) -> list[dict]:
    roles = ["user", "assistant", "tool_call", "tool_output"]
    return [{"id": f"e{i}", "role": roles[i % len(roles)], "content": f"第{i}条内容"} for i in range(n)]


def test_below_interval_is_unchanged_and_does_not_compact():
    src = _events(4)
    out = sc.compact_events(src, compaction_interval=6, overlap_size=2)
    assert out["compacted"] is False
    assert out["events"] == src
    assert out["archived_events"] == []
    assert out["stats"]["triggered"] is False
    assert out["events"][0] is not src[0]


def test_compaction_keeps_overlap_and_archives_older_events():
    src = _events(6)
    out = sc.compact_events(src, compaction_interval=6, overlap_size=2)
    assert out["compacted"] is True
    assert len(out["events"]) == 3  # 1 条摘要 + 2 条重叠保留
    assert out["events"][0]["kind"] == "compaction_summary"
    assert out["events"][0]["meta"]["compacted_count"] == 4
    assert out["events"][0]["meta"]["overlap_kept"] == 2
    assert out["events"][0]["meta"]["summary_of_ids"] == ["e0", "e1", "e2", "e3"]
    assert [e["id"] for e in out["events"][1:]] == ["e4", "e5"]
    assert [e["id"] for e in out["archived_events"]] == ["e0", "e1", "e2", "e3"]
    assert out["stats"]["compacted_count"] == 4
    assert out["stats"]["method"] == "deterministic_extractive"
    # 原输入未被修改
    assert len(src) == 6 and "meta" not in src[0]


def test_deterministic_summary_reports_roles_and_content():
    out = sc.compact_events(_events(3), compaction_interval=3, overlap_size=0)
    summary = out["events"][0]
    assert "压缩了 3 条历史事件" in summary["content"]
    assert "user" in summary["content"] and "assistant" in summary["content"]
    assert "第0条内容" in summary["content"]
    assert out["archived_events"][0]["role"] == "user"


def test_custom_summarizer_is_used_and_audited():
    seen = {}

    def summarizer(older):
        seen["roles"] = [e["role"] for e in older]
        return "自定义摘要"

    out = sc.compact_events(_events(4), compaction_interval=4, overlap_size=1,
                            max_summary_chars=64, summarizer=summarizer)
    assert out["events"][0]["content"] == "自定义摘要"
    assert out["events"][0]["meta"]["method"] == "custom"
    assert out["stats"]["summarizer_error"] is None
    assert seen["roles"] == ["user", "assistant", "tool_call"]


def test_failed_summarizer_falls_back_to_deterministic_with_error_recorded():
    def bad(_older):
        raise RuntimeError("summary backend down")

    out = sc.compact_events(_events(4), compaction_interval=4, overlap_size=1, summarizer=bad)
    assert out["events"][0]["meta"]["method"] == "deterministic_extractive"
    assert "summary backend down" in out["stats"]["summarizer_error"]
    assert "压缩了 3 条历史事件" in out["events"][0]["content"]


def test_empty_custom_summary_is_rejected_and_falls_back():
    out = sc.compact_events(_events(4), compaction_interval=4, overlap_size=1,
                            summarizer=lambda _older: "   ")
    assert out["events"][0]["meta"]["method"] == "deterministic_extractive"
    assert "返回空摘要" in out["stats"]["summarizer_error"]


def test_summary_truncation_sets_flag():
    out = sc.compact_events(_events(5), compaction_interval=5, overlap_size=0,
                            max_summary_chars=40, summarizer=lambda _older: "长" * 200)
    assert out["stats"]["truncated"] is True
    assert len(out["events"][0]["content"]) <= 40
    assert out["events"][0]["meta"]["truncated"] is True
    assert out["events"][0]["content"].endswith("[truncated]")


def test_invalid_event_and_compaction_parameters_are_rejected():
    with pytest.raises(ValueError):
        sc.compact_events("not-a-list")
    with pytest.raises(ValueError):
        sc.compact_events([{"content": "no role"}], compaction_interval=2, overlap_size=0)
    with pytest.raises(ValueError):
        sc.compact_events(_events(2), compaction_interval=1, overlap_size=0)
    with pytest.raises(ValueError):
        sc.compact_events(_events(2), compaction_interval=3, overlap_size=3)
    with pytest.raises(ValueError):
        sc.compact_events(_events(2), compaction_interval=3, overlap_size=0, max_summary_chars=8)


def test_state_prefixes_and_isolation():
    a = sc.SessionState("s-a")
    b = sc.SessionState("s-b")
    a.set("user:name", "阿青")
    a.set("app:mode", {"loud": False})
    a.set("temp:draft", "临时草稿")
    assert a.get("user:name") == "阿青"
    assert b.get("user:name") is None
    with pytest.raises(ValueError):
        a.set("unknown:key", 1)
    with pytest.raises(ValueError):
        a.set("user:", 1)
    with pytest.raises(ValueError):
        a.set("user:bad", object())
    assert a.delete("temp:draft") is True
    assert a.delete("temp:draft") is False
    a.set("temp:none", None)
    assert a.delete("temp:none") is True  # 值为 None 也能正确删除
    assert a.keys("user:") == ["user:name"]
    assert a.keys() == ["app:mode", "user:name"]


def test_state_get_snapshot_are_deep_copies():
    a = sc.SessionState("s")
    a.set("app:cfg", {"items": [1, 2]})
    got = a.get("app:cfg")
    got["items"].append(99)
    snap = a.snapshot()
    snap["app:cfg"]["items"].clear()
    assert a.get("app:cfg") == {"items": [1, 2]}


def test_temp_state_is_not_persisted_but_roundtrip_keeps_user_app():
    a = sc.SessionState("persist-1")
    a.set("user:lang", "zh")
    a.set("app:theme", "dark")
    a.set("temp:buffer", "only-this-session")
    exported = a.export_persistable()
    assert set(exported["values"]) == {"user:lang", "app:theme"}
    raw = a.to_persistable_json()
    assert "temp:buffer" not in raw
    b = sc.SessionState.from_persistable(raw)
    assert b.session_id == "persist-1"
    assert b.snapshot() == {"user:lang": "zh", "app:theme": "dark"}
    with pytest.raises(ValueError):
        sc.SessionState.from_persistable({"session_id": "x", "values": {"temp:a": 1}})
    with pytest.raises(ValueError):
        sc.SessionState.from_persistable("{bad json")


def test_explicit_cross_session_share_skips_temp_and_reports_missing():
    src = sc.SessionState("src")
    dst = sc.SessionState("dst")
    src.set("user:name", "青龙")
    src.set("app:mode", "focus")
    src.set("temp:scratch", "x")
    report = src.share_to(dst, keys=["user:name", "app:mode", "temp:scratch", "user:missing"])
    assert report["shared"] == ["user:name", "app:mode"]
    assert report["skipped_temp"] == ["temp:scratch"]
    assert report["missing"] == ["user:missing"]
    assert dst.get("user:name") == "青龙"
    assert dst.get("app:mode") == "focus"
    assert dst.get("temp:scratch") is None
    assert src.get("temp:scratch") == "x"
    # 不指定 keys 时只共享全部可持久化键
    dst2 = sc.SessionState("dst2")
    report2 = src.share_to(dst2)
    assert report2["shared"] == ["app:mode", "user:name"]
    assert report2["skipped_temp"] == ["temp:scratch"]
    with pytest.raises(TypeError):
        src.share_to({})
    with pytest.raises(ValueError):
        src.share_to(dst, keys=["bad"])


def test_from_persistable_rejects_nan_and_empty_session():
    with pytest.raises(ValueError):
        sc.SessionState("")
    with pytest.raises(ValueError):
        sc.SessionState("s").set("app:x", float("nan"))
    with pytest.raises(ValueError):
        sc.SessionState.from_persistable(json.dumps({"session_id": "", "values": {}}))
