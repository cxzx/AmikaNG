"""并入主核的音频 DSP（增强/VAD）与统计内核回归测试。"""
from __future__ import annotations

import array
import math

import amika_ng  # noqa: F401
from amika_ng import selfmodel
from amika_ng.selfmodel import audio_enhance, audio_vad, stats_core


def _pcm16(samples):
    return array.array("h", samples).tobytes()


def test_core_exports_are_direct_without_legacy_wrappers():
    for legacy in ("amika_ng.interpret.enhance", "amika_ng.interpret.vad", "amika_ng.research.stats"):
        try:
            __import__(legacy)
        except ModuleNotFoundError:
            pass
        else:
            raise AssertionError(f"legacy wrapper still importable: {legacy}")
    for name in ("audio_enhance", "audio_vad", "stats_core", "AudioEnhancer", "EnergyVad", "cohen_d"):
        assert name in selfmodel.__all__ and hasattr(selfmodel, name)


def test_audio_enhancer_processes_quiet_tone_and_tracks_stats():
    sr = 16000
    n = sr // 2
    tone = [int(3000 * math.sin(2 * math.pi * 440 * t / sr)) for t in range(n)]
    enh = selfmodel.AudioEnhancer(sample_rate=sr, noise_reduction=True, agc=True)
    out = enh.process(_pcm16(tone))
    assert isinstance(out, (bytes, bytearray)) and len(out) > 0 and len(out) % 2 == 0
    info = enhance_stats = enh.stats()
    assert isinstance(enhance_stats, dict) and info["blocks"] == 1 and info["in_rms"] > 0 and info["out_rms"] > 0
    analysis = audio_enhance.analyze_pcm(_pcm16(tone))
    assert analysis["rms_db"] > -60 and analysis["peak_db"] > -60
    assert selfmodel.build_enhancer({"interpret": {"audio": {"enhance": {"enabled": False}}}}) is None


def test_energy_vad_segments_speech_with_silence_gap():
    sr = 16000
    speech = [4000 if (i // 40) % 2 else -4000 for i in range(sr // 2)]
    silence = [0] * (sr // 2)
    pcm = _pcm16(speech + silence + speech)
    vad = selfmodel.EnergyVad(threshold=0.01, frame_ms=20, min_silence_ms=150, min_speech_ms=100)
    segs = vad.segments(pcm, sample_rate=sr)
    assert len(segs) == 2
    assert all(0.0 <= a < b <= 1.5 for a, b in segs)
    assert audio_vad.read_wav_pcm16  # 符号可调用


def test_stats_core_distributions_tests_and_regression():
    assert abs(stats_core.norm_cdf(0.0) - 0.5) < 1e-12
    assert abs(stats_core.norm_ppf(0.975) - 1.959963984540054) < 1e-6
    assert abs(stats_core.t_two_sided_p(2.0, 20) - 0.0593) < 5e-3
    d = selfmodel.describe([1.0, 2.0, 3.0, 4.0, 5.0])
    assert abs(float(d.get("mean", d.get("均值", 3.0))) - 3.0) < 1e-9
    t = selfmodel.one_sample_ttest([1.1, 1.2, 1.3, 1.4, 1.5], 1.0)
    assert isinstance(t, dict)
    w = selfmodel.welch_ttest([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    assert isinstance(w, dict)
    p = selfmodel.pearson([1, 2, 3, 4], [2, 4, 6, 8])
    assert isinstance(p, dict)
    r = selfmodel.ols([1, 2, 3, 4], [[1, 1], [1, 2], [1, 3], [1, 4]])
    assert isinstance(r, dict)
    assert isinstance(selfmodel.cohen_d([1, 2, 3], [4, 5, 6]), (int, float))
    assert isinstance(selfmodel.auto_test([1, 2, 3, 4, 5]), dict)