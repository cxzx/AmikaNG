import json
import math
import wave

import pytest

from amika_ng import tts_fusion as tf
from amika_ng import voicebank as vb


def _tone(path, sr=16000, seconds=0.2, freq=220.0):
    samples = [0.2 * math.sin(2 * math.pi * freq * i / sr) for i in range(int(sr * seconds))]
    vb._write_wav(path, samples, sr)
    return path


def test_plan_style_and_voice_mapping(tmp_path):
    cfg = {"voicebank": {"dir": str(tmp_path / "voices")}}
    p = tf.plan_speech("别难过，慢慢来，我会一直陪着你。", config=cfg, use_supermodel=False)
    assert p["ok"] and p["style"] == "gentle"
    assert p["voice"] == "moli_rouhe"
    assert p["planner"] in ("amika-super-fusion", "amika-fusion-rules")


def test_plan_explicit_voice_and_dialect_normalization(tmp_path):
    cfg = {"voicebank": {"dir": str(tmp_path / "voices")}}
    p = tf.plan_speech("唔该晒，你系唔系知道点解佢冇嚟？", voice="moli_yujie", lang="yue",
                       config=cfg, use_supermodel=False)
    assert p["voice"] == "moli_yujie"
    assert p["dialect"] == "yue"
    assert "谢谢" in p["planned_text"] or p["normalized"]


def test_plan_chunks_long_text(tmp_path):
    cfg = {"voicebank": {"dir": str(tmp_path / "voices")}}
    text = "第一句话。第二句话！第三句话？" * 8
    p = tf.plan_speech(text, config=cfg, use_supermodel=False)
    assert p["chunk_count"] >= 2
    assert all(len(c) <= 80 for c in p["chunks"])
    assert len(p["pauses"]) == p["chunk_count"] - 1


def test_merge_wavs_keeps_duration(tmp_path):
    a = _tone(tmp_path / "a.wav", seconds=0.2)
    b = _tone(tmp_path / "b.wav", seconds=0.3)
    out = tmp_path / "merged.wav"
    info = tf.merge_wavs([a, b], out, pause_s=0.1)
    assert info["ok"] and out.is_file()
    assert info["chunks"] == 2
    assert 0.55 <= info["duration_s"] <= 0.75


def test_synthesize_fusion_uses_local_tts_and_metadata(tmp_path, monkeypatch):
    import amika_ng.voice_studio as vs
    cfg = {"voicebank": {"dir": str(tmp_path / "voices")}, "voice_studio": {"output_dir": str(tmp_path / "out")}}

    def fake_synth(text, *, voice=None, lang="zh-CN", style=None, out_path=None, config=None,
                   backend="auto", use_supermodel=True):
        p = vs.synthesize(
            text, voice=voice, lang=lang, style=style, out_path=out_path, config=config,
            backend=backend, use_supermodel=False)
        p["voice"] = voice or ""
        return p

    # 直接 mock VoiceStudio.synthesize，验证融合层拼接/元数据
    def fake_vs(text, *, voice=None, lang="zh-CN", out_path=None, config=None, **kw):
        path = tmp_path / f"seg_{abs(hash(text))}.wav"
        _tone(path, seconds=0.15)
        return {"ok": True, "audio": str(path), "bytes": path.stat().st_size, "backend": "local",
                "engine": "fake-tones", "voice": voice or "", "lang": lang, "format": "wav"}

    monkeypatch.setattr(vs, "synthesize", fake_vs)
    out = tmp_path / "fusion.wav"
    info = tf.synthesize_fusion("第一句。第二句。", voice="longnv", out_path=out, config=cfg,
                                use_supermodel=False)
    assert info["ok"] and info["fusion"] is True
    assert info["voice"] == "longnv"
    assert out.is_file() and info["bytes"] > 44
    assert info["chunk_count"] >= 1
    assert info["planner"] == "amika-fusion-rules"


def test_fusion_status_boundary():
    s = tf.fusion_status()
    assert s["ok"] and "boundary" in s
    assert "不冒充声学大模型" in s["boundary"]


def test_supermodel_style_never_raises(tmp_path):
    style, info = tf._supermodel_style("你好", config={"voicebank": {"dir": str(tmp_path / "v")}})
    assert isinstance(style, str)
    assert isinstance(info, dict) and "used" in info


def test_cli_parser_supports_fusion():
    from amika_ng.cli import build_parser
    args = build_parser().parse_args(["voicebank", "fusion", "你好", "--style", "gentle", "--no-supermodel"])
    assert args.vb_action == "fusion" and args.style == "gentle" and args.no_supermodel is True

def test_selfvoice_fallback_produces_wav(tmp_path):
    from amika_ng.selfvoice import SelfVoiceTts
    import wave
    eng = SelfVoiceTts()
    out = tmp_path / "self.wav"
    p = eng.synthesize("你好，自研兜底。", "zh-CN", out_wav=out)
    with wave.open(str(p), "rb") as w:
        assert w.getframerate() == 16000 and w.getnframes() > 1600
    assert out.is_file() and out.stat().st_size > 44


def test_voice_studio_local_falls_back_to_selfvoice_without_piper(tmp_path):
    import amika_ng.voice_studio as vs
    cfg = {"interpret": {"tts": {"enabled": True, "engine": "piper", "binary": str(tmp_path / "missing_piper"),
                                 "voices": {"zh-CN": str(tmp_path / "missing.onnx")}}},
           "voicebank": {"dir": str(tmp_path / "voices")}}
    out = tmp_path / "fallback.wav"
    info = vs._local_synthesize("没有 Piper 也能朗读。", "zh-CN", out, cfg, voice="longnv")
    assert info["ok"] and out.is_file() and info["bytes"] > 44
    assert info["engine"] in ("amika-self-speech-neural", "amika-self-formant")


def test_build_tts_explicit_self_engine(tmp_path):
    from amika_ng.interpret.live import build_tts
    from amika_ng.selfvoice import SelfVoiceTts
    cfg = {"interpret": {"tts": {"enabled": True, "engine": "self"}},
           "voicebank": {"dir": str(tmp_path / "voices")}}
    tts = build_tts(cfg)
    assert isinstance(tts, SelfVoiceTts)
    assert tts.available("zh-CN") and tts.available("ru-RU")
