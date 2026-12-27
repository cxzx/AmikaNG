"""自研产品线与第三方模型的红线测试：自研产品（东方青龙/龙女）不许套第三方模型。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from amika_ng.product_policy import (  # noqa: E402
    ProductPolicyError,
    assert_self_product_models,
    assert_serving_allows_self,
    check_config,
    check_provider_types,
    check_serving_chain,
    classify,
    is_self_developed,
    is_third_party,
)


@pytest.mark.parametrize("model", ["amika-super-1", "amika", "amika-super", "qinglong-p1"])
def test_self_models_are_self(model):
    assert classify(model) == "self"
    assert is_self_developed(model)
    assert not is_third_party(model)


@pytest.mark.parametrize("model", [
    "glm-5.3-flash", "claude-sonnet-5.5", "gpt-6.2-sol", "kimi-k3.2-flash", "copilot",
    "deepseek-local-1", "qwen2.5-3b",
])
def test_third_party_models_are_rejected(model):
    assert is_third_party(model)
    assert not is_self_developed(model)
    with pytest.raises(ProductPolicyError):
        assert_self_product_models(["amika-super-1", model])


def test_local_third_party_is_still_third_party():
    """本地 Qwen 也是第三方权重，不能因为"离线"就算自研。"""
    assert classify("deepseek-local-1") == "third_party_local"
    assert classify("qwen2.5-3b-instruct") in ("third_party_open", "third_party_local")


def test_pure_self_line_passes():
    assert_self_product_models(["amika-super-1", "qinglong-p1"])  # 不抛错即通过


def test_provider_type_check():
    assert check_provider_types(["amika_super", "amika_self"]) == []
    assert set(check_provider_types(["amika_super", "copilot", "openai"])) == {"copilot", "openai"}


def test_config_guard_off_by_default():
    assert check_config({"providers": [{"type": "copilot"}]})["checked"] is False


def test_config_guard_blocks_mixed_line():
    cfg = {"product_line": {"self_only": True},
           "providers": [{"type": "amika_super", "name": "amika-super-1"},
                         {"type": "copilot", "name": "copilot"}]}
    res = check_config(cfg)
    assert res["checked"] and res["ok"] is False
    assert any("copilot" in p for p in res["problems"])


def test_config_guard_accepts_pure_self_line():
    cfg = {"product_line": {"self_only": True},
           "providers": [{"type": "amika_super", "name": "amika-super-1"}]}
    res = check_config(cfg)
    assert res["checked"] and res["ok"] is True


# ── 自研仅测评/训练：不能进线上主链 ───────────────────────────────
def test_self_model_not_allowed_in_serving_chain():
    with pytest.raises(ProductPolicyError):
        assert_serving_allows_self(["amika_super"])
    assert_serving_allows_self(["copilot", "openai"])  # 通道可以
    assert check_serving_chain(["amika_super", "amika_p1", "openai"]) == ["amika_super", "amika_p1"]


def test_serving_config_rejects_self_provider():
    cfg = {"product_line": {"self_serving": False},
           "providers": [{"type": "amika_super", "name": "amika-super-1"},
                         {"type": "openai", "name": "glm-5.3-flash"}]}
    res = check_config(cfg)
    assert res["checked"] and res["ok"] is False
    assert any("amika_super" in p for p in res["problems"])


def test_serving_config_accepts_channel_only():
    cfg = {"product_line": {"self_serving": False},
           "providers": [{"type": "openai", "name": "glm-5.3-flash"}]}
    res = check_config(cfg)
    assert res["checked"] and res["ok"] is True


def test_self_is_eval_training_purpose():
    """自研模型在策略里被标记为测评/训练用途，不是线上产品后端。"""
    assert is_self_developed("amika-super-1")
    assert check_serving_chain(["amika_super"]) == ["amika_super"]