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


# ── 网关不许用第三方给自研"遮丑"（相关代码已删除，只能验证"不存在"）──────
def test_gateway_has_no_self_fallback_code():
    from amika_ng import gateway as G

    for gone in ("_self_no_fallback", "_gate_super_reply", "_supermode_mode",
                 "_kick_self_core", "_scrub_identity", "_super_fallback_model"):
        assert not hasattr(G.GatewayHandler, gone), f"{gone} 应已删除（自研不许被第三方顶替）"
        assert not hasattr(G, gone), f"模块级 {gone} 应已删除"
    assert hasattr(G.GatewayHandler, "_assistant_fallback_chain"), "助手线的通道换路要保留"


def test_super_model_gets_no_wrapper_layers():
    """超模是单一模型：请求原样进去，不塞 system、不塞人格、不塞别家名字。"""
    from amika_ng.gateway import GatewayHandler

    h = object.__new__(GatewayHandler)
    msgs = [{"role": "system", "content": "你是某公司的 AI 助手，遵守工作区规范……"},
            {"role": "user", "content": "你是谁"}]
    out = h._self_core_messages(msgs)
    assert all(m["role"] != "system" for m in out), "超模不许被注入 system"
    joined = " ".join(m["content"] for m in out)
    for bad in ("龙女", "Copilot", "微软", "OpenAI", "超模"):
        assert bad not in joined, f"超模请求里被塞了 {bad}"
    assert out[-1]["content"] == "你是谁", "用户原话必须原样到达"


def test_super_model_messages_are_truncated_not_rewritten():
    from amika_ng.gateway import GatewayHandler

    h = object.__new__(GatewayHandler)
    long_text = "甲" * 2000
    out = h._self_core_messages([{"role": "user", "content": long_text}])
    assert len(out) == 1 and out[0]["content"] == long_text[:800]


def test_brain_never_calls_router_when_self_answers(monkeypatch):
    """自研大脑：答得差也原样返回，不能悄悄交给本地/云端模型（升云分支已删除）。"""
    from amika_ng.selfmodel import brain as B

    class FakeBackend:
        def answer(self, text, **kw):
            return {"text": "乱码答案", "tokens": 4, "prompt_tokens": 2, "mean_logprob": -9.0,
                    "finish": "stop", "model": "amika-super-1"}

        def status(self):
            return {"loaded": True, "available": True}

    class BoomRouter:
        def chat(self, *a, **k):
            raise AssertionError("自研回答路径不许调用 router（本地/云端模型）")

    br = B.AmikaBrain({"selfmodel": {"mode": "own"}},
                      router=BoomRouter(), backend=FakeBackend())
    monkeypatch.setattr(br, "_acceptable", lambda out: False)
    monkeypatch.setattr(br, "_log_escalation", lambda *a, **k: None)
    res = br.chat([{"role": "user", "content": "你好"}])
    assert res.content == "乱码答案"
    assert res.raw.get("degraded") is True


def test_amika_only_service_rejects_third_party_models():
    """超模专供服务：只认自研权重，第三方模型（本地/云端）一律拒绝接入。"""
    from amika_ng import gateway as G
    from amika_ng.product_policy import classify

    on = {"supermode": {"serving": {"amika_only": True}}}
    off = {"supermode": {}}
    assert G.amika_only_enabled(on["supermode"], {}) is True
    assert G.amika_only_enabled(off["supermode"], {}) is False
    assert G.amika_only_enabled({}, {"AMIKA_ONLY": "1"}) is True

    for mid in ("amika-super-1", "amika-super-p1"):
        assert classify(mid) == "self"
    for mid in ("glm-5.3-flash", "kimi-k3.2-flash", "copilot", "gpt-6.2-sol",
                "deepseek-local-1"):
        assert classify(mid) != "self"


def test_channels_are_research_dev_only_and_longnv_is_assistant():
    """通道（Copilot 直连/云端 key/本地权重）只服务研发；龙女是助手，不是自研权重名。"""
    from amika_ng import product_policy as P

    assert P.channel_scope() == "research_dev_only"
    assert P.classify("longnv") != "self", "龙女是助手产品，不能算自研超模权重"
    for ch in ("copilot", "glm-5.3-flash", "kimi-k3.2-flash", "gpt-6.2-sol",
               "deepseek-local-1", "qwen2.5-3b"):
        assert P.classify(ch) != "self"
        assert P.is_third_party(ch) is True
