import json
import math
import wave
import pytest

from amika_ng.selfmodel import speech_corpus as sc
np = sc.np


def test_stft_istft_and_logmag_roundtrip():
    sr = sc.SR
    t = np.arange(sr // 4) / sr
    x = 0.4 * np.sin(2 * math.pi * 440.0 * t) + 0.1 * np.sin(2 * math.pi * 880.0 * t)
    spec = sc.stft_complex(x)
    y = sc.istft(spec, length=len(x))
    assert y.shape == x.shape
    corr = float(np.dot(x, y) / (np.linalg.norm(x) * np.linalg.norm(y) + 1e-9))
    assert corr > 0.95
    mag = sc.stft_mag(x)
    mag2 = sc.mag_from_logmag(sc.logmag_from_wav(x))
    assert mag.shape == mag2.shape
    assert float(np.mean(np.abs(mag - mag2))) < 0.05 * float(np.mean(mag) + 1e-6) + 0.01


def test_griffin_lim_output_shape():
    mag = np.abs(np.fft.rfft(np.random.default_rng(0).normal(size=(40, sc.N_FFT)), axis=1))
    wav = sc.griffin_lim(mag, iterations=4, length=(40 - 1) * sc.HOP)
    assert len(wav) == (40 - 1) * sc.HOP
    assert np.all(np.isfinite(wav))


def test_demo_corpus_train_and_synthesize_smoke(tmp_path):
    corpus = tmp_path / "corpus"
    info = sc.build_demo_corpus(corpus, n_texts=1)
    assert info["ok"] and info["files"] >= 1
    rows = sc.scan_corpus(corpus)
    assert len(rows) == info["files"]
    out_dir = tmp_path / "weights"
    meta = sc.train_mel_speech(corpus, out_dir, epochs=3, seed=5)
    assert meta["ok"] and meta["used_demo_corpus"] is True
    assert (out_dir / "speech_mel.npz").is_file()
    m = sc.AmikaSpeechMel(weights_path=out_dir / "speech_mel.npz")
    assert m.available()
    wav = m.synthesize_samples("你好。", "zh-CN")
    assert len(wav) > 500 and float(np.max(np.abs(wav))) > 0.001


def test_builtin_stage3_model_available_and_synthesizes(tmp_path):
    st = sc.mel_speech_status()
    assert st["ok"] is True
    assert st["engine"] == "amika-self-speech-mel"
    assert st["params"] and st["params"] > 10000
    m = sc.AmikaSpeechMel()
    out = tmp_path / "mel.wav"
    p = m.synthesize("你好，自研声码器。", "zh-CN", out_wav=out)
    assert p.is_file() and out.stat().st_size > 44
    with wave.open(str(out), "rb") as w:
        assert w.getframerate() == 16000 and w.getnframes() > 1000


def test_build_tts_speech3_engine(tmp_path):
    from amika_ng.interpret.live import build_tts
    from amika_ng.selfmodel.speech_corpus import SelfSpeechTtsV3
    cfg = {"interpret": {"tts": {"enabled": True, "engine": "speech3"}},
           "voicebank": {"dir": str(tmp_path / "voices")}}
    tts = build_tts(cfg)
    assert isinstance(tts, SelfSpeechTtsV3)
    assert tts.name == "amika-self-speech-mel" and tts.available("zh-CN")


def test_cli_parser_supports_speech3_actions():
    from amika_ng.cli import build_parser
    a = build_parser().parse_args(["selfmodel", "speech3", "你好", "--out", "x.wav"])
    assert a.sm_action == "speech3" and a.text == ["你好"] and a.out == "x.wav"
    b = build_parser().parse_args(["selfmodel", "speech3-train", "--corpus", "corp", "--epochs", "10"])
    assert b.sm_action == "speech3-train" and b.corpus == "corp" and b.epochs == 10
    c = build_parser().parse_args(["tts", "--engine", "speech3", "你好"])
    assert c.engine == "speech3"


def test_stage4_voice_condition_changes_audio():
    meta = json.loads(sc.builtin_paths()["meta"].read_text(encoding="utf-8"))
    assert meta["version"] == "0.25.0-stage4"
    assert meta["voice_conditioned"] is True and meta["voice_dim"] == 8
    assert meta["feat_dim"] == sc.FEAT_DIM
    m = sc.AmikaSpeechMel()
    a = m.synthesize_samples("你好。", "zh-CN", voice="longnv")
    b = m.synthesize_samples("你好。", "zh-CN", voice="mengwa")
    assert a.shape == b.shape
    assert not np.allclose(a, b)
    vc1, vc2 = sc.voice_condition("longnv"), sc.voice_condition("mengwa")
    assert not np.allclose(vc1, vc2) and vc1[7] == 1.0 and vc2[7] == 1.0
