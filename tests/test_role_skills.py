"""岗位技能层回归：29 人技能矩阵、29 份 PDF 方法来源覆盖、独立完成要求。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "team"))

import role_skills as rs  # noqa: E402


def test_all_29_members_have_four_independent_skills():
    r = rs.audit()
    assert r["members"] == 29
    assert r["profiles"] == 29
    assert not r["missing_profiles"] and not r["extra_profiles"]
    assert not r["problems"]
    assert r["skills_total"] == 116


def test_all_29_pdf_sources_are_used():
    r = rs.audit()
    assert r["sources"] == 29
    assert not r["unused_sources"]


def test_every_skill_has_method_step_check_selftest():
    for mid, p in rs.PROFILES.items():
        for sk in p["skills"]:
            for k in ("name", "method", "step", "check", "test", "key"):
                assert sk[k].strip(), f"{mid}/{sk.get('name')} 缺 {k}"
            assert sk["src"] and all(s in rs.SOURCES for s in sk["src"])


def test_general_base_skills_present_for_all():
    assert len(rs.GENERAL) == 4
    names = [s["name"] for s in rs.GENERAL]
    assert any("幻觉" in n or "事实" in n for n in names)
    assert any("评测" in n for n in names)


def test_prompt_block_is_compact_and_task_ranked():
    block = rs.prompt_block("moyan", "给后端接口做架构评审并检查跨层依赖")
    assert "岗位技能" in block and "独立完成" in block
    assert len(block) <= 1100
    assert "架构分层与接口裁决" in block
    # 不相关任务也必须至少带出本岗最相关技能，不允许空块
    block2 = rs.prompt_block("bailu", "写回归测试")
    assert "测试分层与边界反例" in block2


def test_cards_can_be_written_and_contain_self_test(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "CARD_DIR", tmp_path)
    paths = rs.write_cards()
    assert len(paths) == 29
    body = (tmp_path / "bailu.md").read_text(encoding="utf-8")
    assert "岗位技能卡" in body and "自测" in body and "独立完成" in body
    assert (tmp_path / "_index.json").exists()


def test_orchestrator_injects_role_skills():
    src = (ROOT / "team" / "orchestrator.py").read_text(encoding="utf-8")
    assert "import role_skills as _rolesk" in src
    assert "role_skills_injected" in src