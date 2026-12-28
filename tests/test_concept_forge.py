# -*- coding: utf-8 -*-
"""concept_forge 公共接口行为测试（T246）。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "experiments"))
import concept_forge  # noqa: E402


def test_nonempty_and_schema():
    results = concept_forge.forge_concepts("龙女", "星轨")
    assert 1 <= len(results) <= 5
    for item in results:
        assert set(item) == {"term", "definition", "scenario", "example", "score", "seed"}
        assert 0.0 <= item["score"] <= 1.0
        assert item["term"] not in ("龙女", "星轨")


def test_deterministic_same_seed():
    r1 = concept_forge.forge_concepts("龙女", "潮汐")
    r2 = concept_forge.forge_concepts("龙女", "潮汐")
    assert r1 == r2


def test_identical_concepts_rejected():
    with pytest.raises(ValueError):
        concept_forge.forge_concepts("星轨", " 星轨 ")


def test_empty_concept_rejected():
    with pytest.raises(ValueError):
        concept_forge.forge_concepts("  ", "星轨")


def test_max_terms_respected():
    assert len(concept_forge.forge_concepts("龙女", "机械", {"max_terms": 2})) <= 2


def test_min_score_filters_all():
    assert concept_forge.forge_concepts("龙女", "机械", {"min_score": 2.0}) == []


def test_forbidden_removes_term():
    first = concept_forge.forge_concepts("龙女", "星轨")[0]["term"]
    rest = concept_forge.forge_concepts("龙女", "星轨", {"forbidden": [first]})
    assert all(item["term"] != first for item in rest)
