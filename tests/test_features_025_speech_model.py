import wave
import pytest

from amika_ng.selfmodel import speech as sp
np = sp.np


def test_builtin_speech_weights_exist_and_status():
    st = sp.speech_status()
    assert st["ok"] is True
    assert st["engine"] == "amika-self-speech-neural"
    assert st["weights_present"] is True
    assert st["params"] and st["params"] > 1000


def test_speech_model_directly_synthesizes_wav(tmp_path):
    model = sp.AmikaSpeech()
    out = tmp_path / "speech.wav"
    p = model.synthesize("你好，这是自研声学模型直接合成。", "zh-CN", out_wav=out)
    assert p.is_file() and out.stat().st_size > 44
    with wave.open(str(out), "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        assert w.getnframes() > 3200
        raw = w.readframes(w.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    assert float(np.max(np.abs(samples))) > 0.05
    assert float(np.sqrt(np.mean(samples ** 2))) > 0.005


def test_speech_model_deterministic(tmp_path):
    model = sp.AmikaSpeech()
    a = model.synthesize_samples("测试确定性。", "zh-CN")
    b = model.synthesize_samples("测试确定性。", "zh-CN")
    assert a.shape == b.shape
    assert np.allclose(a, b)


def test_speech_model_handles_punctuation_and_multilingual():
    model = sp.AmikaSpeech()
    units = sp.text_units("Hello，世界！Привет.")
    assert any(u["pause"] for u in units)
    assert len(model.text_units("Привет, мир!")) if hasattr(model, "text_units") else True
    for text in ("Hello, this is Amika.", "Привет, это Амика.", "你好世界。"):
        s = model.synthesize_samples(text, "auto")
        assert len(s) > 1000 and np.max(np.abs(s)) > 0.01


def test_speech_model_with_voicebank_voice(tmp_path):
    model = sp.AmikaSpeech()
    out = tmp_path / "v.wav"
    p = model.synthesize("别难过，慢慢来。", "zh-CN", out_wav=out, voice="moli_rouhe")
    assert p.is_file() and out.stat().st_size > 44


def test_train_speech_model_smoke(tmp_path):
    meta = sp.train_speech_model(tmp_path, epochs=12, seed=7)
    assert meta["ok"] and meta["epochs"] == 12
    assert (tmp_path / "speech.npz").is_file() and (tmp_path / "speech_meta.json").is_file()
    m = sp.AmikaSpeech(weights_path=tmp_path / "speech.npz")
    assert m.available()
    assert len(m.synthesize_samples("测试训练。", "zh-CN")) > 100


def test_build_tts_speech_engine_uses_self_speech(tmp_path):
    from amika_ng.interpret.live import build_tts
    from amika_ng.selfmodel.speech import SelfSpeechTts
    cfg = {"interpret": {"tts": {"enabled": True, "engine": "speech"}},
           "voicebank": {"dir": str(tmp_path / "voices")}}
    tts = build_tts(cfg)
    assert isinstance(tts, SelfSpeechTts)
    assert tts.name == "amika-self-speech-neural"
    assert tts.available("zh-CN")


def test_cli_parser_supports_speech_actions():
    from amika_ng.cli import build_parser
    a = build_parser().parse_args(["selfmodel", "speech", "你好", "--out", "x.wav"])
    assert a.sm_action == "speech" and a.text == ["你好"] and a.out == "x.wav"
    b = build_parser().parse_args(["selfmodel", "speech-train", "--epochs", "20"])
    assert b.sm_action == "speech-train" and b.epochs == 20


def test_pinyin_and_multilingual_g2p_units():
    assert sp.pinyin_readings().get("龙") == "long2"
    assert sp.pinyin_readings().get("你") == "ni3"
    units = sp.text_units("你好")
    assert any(u.get("vowel") == "i" and u.get("tone") == 3 and u.get("initial") == "n" for u in units)
    assert any(u.get("vowel") == "a" and u.get("tone") == 3 and u.get("initial") == "h" for u in units)
    ru = [u for u in sp.text_units("Привет") if not u.get("pause")]
    assert any(u.get("vowel") == "i" for u in ru) and any(u.get("vowel") == "e" for u in ru)


def test_speech_meta_stage2():
    import json
    meta = json.loads((sp.builtin_paths()["meta"]).read_text(encoding="utf-8"))
    assert meta["version"] == "0.25.0-stage2"
    assert meta["input_dim"] == 32
