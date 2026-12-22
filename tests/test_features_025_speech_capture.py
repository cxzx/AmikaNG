"""阶段 5 配套：真实录音内录/切片/语料构建测试（不触真实录音设备与 Whisper）。"""
from __future__ import annotations

import json
from pathlib import Path

import amika_ng.selfmodel.speech_capture as cap

np = cap.np


def test_split_text_chunks_basic():
    assert cap._split_text_chunks("你好", max_chars=24) == ["你好"]
    assert cap._split_text_chunks("", max_chars=24) == []
    long = "第一句话很长很长很长。第二句话也很长很长很长。第三句话。" * 2
    chunks = cap._split_text_chunks(long, max_chars=12)
    assert len(chunks) >= 3
    assert all(0 < len(c) <= 12 for c in chunks)


def test_wav_roundtrip_and_eval(tmp_path: Path):
    sr = 16000
    t = np.arange(sr, dtype=np.float64) / sr
    x = 0.3 * np.sin(2 * np.pi * 220.0 * t)
    p = tmp_path / "tone.wav"
    cap._write_samples_wav(p, x, sr)
    y, r = cap._read_wav_pcm16(p)
    assert r == sr
    assert len(y) == len(x)
    assert 0.25 < float(np.max(np.abs(y))) < 0.95


def test_build_corpus_from_recording_monkeypatch(tmp_path: Path, monkeypatch):
    sr = 16000
    t = np.arange(sr * 4, dtype=np.float64) / sr
    x = 0.3 * np.sin(2 * np.pi * 200.0 * t)
    wav = tmp_path / "rec.wav"
    cap._write_samples_wav(wav, x, sr)

    def fake_transcribe(path, **kw):
        return {"ok": True, "detected_language": "zh", "segments": [
            {"start": 0.2, "end": 1.6, "text": "你好，我是小龙女。"},
            {"start": 2.0, "end": 3.8, "text": "今天天气真好，我们一起学习吧。"},
            {"start": 3.85, "end": 3.86, "text": "太短"},
        ]}

    monkeypatch.setattr(cap, "transcribe_wav", fake_transcribe)
    out = tmp_path / "corpus"
    res = cap.build_corpus_from_recording(wav, out, lang="zh", voice="longnv", speaker="real_test")
    assert res["ok"] is True
    assert res["clips"] >= 2
    assert res["skipped"] >= 1
    m = [json.loads(l) for l in (out / "manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(m) == res["clips"]
    for r in m:
        assert (out / r["audio"]).is_file()
        assert r["text"] and r["voice"] == "longnv" and r["speaker"] == "real_test"
        assert (out / (r["audio"].replace(".wav", ".txt"))).read_text(encoding="utf-8") == r["text"]