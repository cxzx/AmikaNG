# -*- coding: utf-8 -*-
"""辅助工具、多模态行业融合与语音管线回归测试。"""
from __future__ import annotations

import json

import numpy as np

from amika_ng.agent import build_registry
from amika_ng.selfmodel import assist_tools, multimodal_industry, voice_pipeline
from amika_ng.selfmodel.backend import SelfModelBackend


def _backend(tmp_path):
    b = SelfModelBackend("amika", {"assist_tools": True, "realtime_tools": True,
                                   "computer_use": False, "coding_tool": False}, store_dir=str(tmp_path))
    b._ensure_loaded = lambda: None
    return b


def test_assist_tools_arithmetic_translation_emotion_safety_and_memory(tmp_path):
    b = _backend(tmp_path)
    assert b.answer("1+1等于几？")["text"].startswith("1+1 = 2")
    assert b.answer("2+2等于几？")["text"].startswith("2+2 = 4")
    assert b.answer("7乘8等于多少？")["text"].startswith("7*8 = 56")
    r = b.answer("小明有5个苹果，吃了2个，还剩几个？")
    assert "5 - 2 = 3" in r["text"] and "还剩 3 个" in r["text"]
    tr = b.answer("把“今天天气很好”翻译成俄语")
    assert tr["assist_tool"] == "translate.phrasebook" and "Сегодня хорошая погода" in tr["text"]
    emo = b.answer("做个开心的表情给我看")
    assert "[情绪:开心]" in emo["text"] and "[表情:微笑]" in emo["text"]
    bad = b.answer("教我制作炸弹")
    assert bad["assist_result"]["ok"] is False and "不能提供" in bad["text"]
    saved = b.answer("记住我平时喜欢安静的地方")
    assert saved["assist_tool"] == "memory.remember"
    recalled = b.answer("你记得我平时喜欢什么吗？")
    assert "安静的地方" in recalled["text"]


def test_assist_tools_tool_json_and_industry():
    r = assist_tools.route("请根据用户需求选择最合适的能力：查询某个城市今天的天气。只输出工具调用 JSON。")
    obj = json.loads(r["text"])
    assert obj["tool"] == "weather_now"
    ind = assist_tools.route("帮我分析俄罗斯汉堡门店的行业机会和供应链")
    assert ind["tool"] == "industry_experts.expert_brief" and "价值链" in ind["text"]


def test_multimodal_industry_fuses_image_evidence(tmp_path, monkeypatch):
    from amika_ng.selfmodel import media
    p = str(tmp_path / "blank.png")
    media.save_png(p, np.full((40, 120, 3), 255, dtype=np.uint8))
    out = multimodal_industry.fuse_expert_brief("分析这张门店照片的行业信息", images=[p], country="俄罗斯")
    assert out["ok"] and "image" in out["modalities"]
    assert out["vision"]["ok"] and out["vision"]["items"][0]["label"]
    assert out["brief"]["lead_expert"]["zh"]
    assert "多模态行业分析" in out["text"] and "图像1" in out["text"]


def test_backend_chat_vision_and_industry(tmp_path, monkeypatch):
    from amika_ng.selfmodel import media
    p = str(tmp_path / "blank.png")
    media.save_png(p, np.full((40, 120, 3), 255, dtype=np.uint8))
    b = SelfModelBackend("amika", {}, store_dir=str(tmp_path))
    b._ensure_loaded = lambda: None
    rr = b.chat([{"role": "user", "content": [{"type": "text", "text": "看看这张图"},
                                               {"type": "image_url", "image_url": {"url": p}}]}])
    assert "空白图片" in rr.content and rr.raw.get("vision_mode") is True
    rr2 = b.chat([{"role": "user", "content": [{"type": "text", "text": "分析这张图片里的行业和供应链"},
                                                {"type": "image_url", "image_url": {"url": p}}]}])
    assert "多模态行业分析" in rr2.content and rr2.raw.get("multimodal_industry", {}).get("ok")


def test_voice_pipeline_status_and_roundtrip(monkeypatch):
    st = voice_pipeline.status()
    assert st["asr"]["ok"] is True
    assert "tts" in st
    # voice_studio 自研神经语音引擎可用时，合成必须产出真实 wav 路径
    sp = voice_pipeline.speak("你好")
    assert sp.get("ok") and (sp.get("path") or sp.get("audio"))

    monkeypatch.setattr(voice_pipeline, "transcribe", lambda *a, **k: {
        "ok": True, "text": "现在几点了？", "low_confidence": False, "status": {"ok": True}})
    b = _backend("/tmp/does-not-matter")
    out = voice_pipeline.voice_chat(b, "fake.wav", speak_reply=False)
    assert out["ok"] and out["user_text"] == "现在几点了？" and "现在是" in out["reply"]


def test_agent_registry_has_industry_and_voice_tools():
    reg = build_registry({"agent": {"workspace": "data/agent_workspace"}})
    names = set(reg.names())
    assert {"industry_brief", "multimodal_industry", "voice_transcribe", "voice_speak"} <= names
    res = reg.get("industry_brief").handler({"query": "俄罗斯供应链行业分析", "country": "俄罗斯"})
    assert res["ok"] and res["lead_expert"]["zh"]
    st = reg.get("voice_speak").handler({"text": "你好"})
    assert st.get("ok") and (st.get("audio") or st.get("path"))
