"""成员记忆隔离回归测试（team/orchestrator.py）。

验证：
1. 默认策略下，A 的 recall 读不到 B 的私有记忆；
2. B 主动公开的结论摘要，A 能读到（但只到摘要粒度）；
3. 执行完任务后 remember() 会写私有记忆 + 公开摘要，且两边内容不同层级；
4. cross_member_read=true 时才恢复旧的跨成员读取。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TEAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TEAM))

import orchestrator as O  # noqa: E402


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    mem = tmp_path / "memory"
    shared = mem / "shared"
    shared.mkdir(parents=True)
    monkeypatch.setattr(O, "MEMORY", mem)
    monkeypatch.setattr(O, "MEMORY_SHARED", shared)
    monkeypatch.setattr(O, "MEMORY_POLICY_FILE", tmp_path / "memory_policy.json")
    monkeypatch.setattr(O, "TRANSCRIPTS", tmp_path / "transcripts")
    (tmp_path / "transcripts").mkdir(exist_ok=True)
    monkeypatch.setattr(O, "journal", lambda *a, **k: None)
    monkeypatch.setattr(O, "MEMBERS", {
        "a": {"name": "甲", "post": "测试岗A"},
        "b": {"name": "乙", "post": "测试岗B"},
    })
    (tmp_path / "memory_policy.json").write_text(
        json.dumps({"cross_member_read": False, "publish_abstract": True}), encoding="utf-8")
    return tmp_path


def test_private_memory_not_visible(sandbox):
    (sandbox / "memory" / "b.md").write_text(
        "# 乙的长期记忆\n\n## 2026-12-27 10:00 · code\n- 接到的活：密钥 token 为 SECRET-abc123 的接口联调\n",
        encoding="utf-8")
    out = O.recall("a", "密钥 token 接口联调", sandbox, limit=6)
    assert "SECRET-abc123" not in out, "默认隔离下不得读到同事私有记忆"
    assert "同事记忆" not in out


def test_shared_abstract_visible(sandbox):
    (sandbox / "memory" / "shared" / "b.md").write_text(
        "# 乙 公开的结论摘要\n\n## 2026-12-27 10:05 · code\n- 接口联调已通过，凭据只放 C 盘 vault\n",
        encoding="utf-8")
    out = O.recall("a", "接口联调 凭据", sandbox, limit=6)
    assert "共享摘要/b" in out
    assert "接口联调已通过" in out


def test_remember_splits_private_and_public(sandbox):
    O.remember("b", "code", "把语音探针迁到 train 通道", "结论：已迁移，日志在 D 盘，token=SECRET-abc123 不要外发")
    private = (sandbox / "memory" / "b.md").read_text(encoding="utf-8")
    public = (sandbox / "memory" / "shared" / "b.md").read_text(encoding="utf-8")
    assert "接到的活" in private
    assert "接到的活" not in public, "公开摘要不得包含任务原文"
    assert "已迁移" in public


def test_cross_member_read_opt_in_restores_old_behavior(sandbox):
    (sandbox / "memory_policy.json").write_text(
        json.dumps({"cross_member_read": True, "publish_abstract": True}), encoding="utf-8")
    (sandbox / "memory" / "b.md").write_text(
        "# 乙的长期记忆\n\n## 2026-12-27 10:00 · code\n- 结论要点：向量检索召回率 0.72\n",
        encoding="utf-8")
    out = O.recall("a", "向量检索召回率", sandbox, limit=6)
    assert "同事记忆/b" in out