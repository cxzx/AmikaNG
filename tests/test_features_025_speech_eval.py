"""阶段 5：自研语音质量评测 + 自动迭代训练测试。"""
from __future__ import annotations

import json
from pathlib import Path

import amika_ng.selfmodel.speech_corpus as sc
import amika_ng.selfmodel.speech_eval as se

np = se.np


def test_audio_metrics_and_proxy_sane():
    sr = 16000
    t = np.arange(sr) / sr
    sine = 0.4 * np.sin(2 * np.pi * 180.0 * t)
    m1 = se.evaluate_audio(sine, sr)
    assert m1["finite"] is True
    assert abs(m1["duration_s"] - 1.0) < 0.05
    assert 1.0 <= m1["proxy_score"] <= 5.0
    assert m1["is_human_mos"] is False
    zeros = np.zeros(sr)
    m0 = se.evaluate_audio(zeros, sr)
    assert m0["proxy_score"] < m1["proxy_score"]
    assert se.evaluate_audio(np.zeros(0), sr)["proxy_score"] == 1.0


def test_quality_proxy_penalizes_clipping_and_noise():
    sr = 16000
    t = np.arange(sr) / sr
    clean = 0.35 * np.sin(2 * np.pi * 200.0 * t)
    clipped = np.clip(clean * 4.0, -1.0, 1.0)
    noise = np.random.default_rng(1).uniform(-0.5, 0.5, sr)
    s_clean = se.quality_proxy_score(se.audio_metrics(clean, sr))
    s_clip = se.quality_proxy_score(se.audio_metrics(clipped, sr))
    s_noise = se.quality_proxy_score(se.audio_metrics(noise, sr))
    assert s_clip < s_clean
    assert s_noise < s_clean + 0.5  # 噪声不应被评成高分


def test_evaluate_model_reports_proxy_not_mos():
    ev = se.evaluate_model(texts=["你好，我是东方青龙小龙女。"])
    assert ev["ok"] is True
    assert ev["engine"] == "amika-self-speech-mel"
    assert 1.0 <= ev["mean_proxy_score"] <= 5.0
    assert ev["is_human_mos"] is False
    assert ev["human_level_claimed"] is False
    assert "非真人 MOS" in ev["boundary"] or "不等价于真人级" in ev["boundary"]


def test_auto_train_roundtrip_on_demo_corpus(tmp_path: Path):
    corpus = tmp_path / "corpus"
    sc.build_demo_corpus(corpus, n_texts=1)
    out = tmp_path / "auto_out"
    rep = se.auto_train(corpus, out, target_score=4.9, max_rounds=1, epochs_first=2,
                        epochs_step=1, verbose=False)
    assert rep["ok"] is True
    assert len(rep["rounds"]) == 1
    assert rep["rounds"][0]["ok"] is True
    assert (out / sc.WEIGHTS_FILE).is_file()
    assert (out / sc.META_FILE).is_file()
    assert (out / "autotrain_report.json").is_file()
    assert rep["human_level_claimed"] is False
    assert rep["used_demo_corpus"] is True
    assert rep["reached_target"] is False
    assert "演示语料" in rep["boundary"]
    saved = json.loads((out / "autotrain_report.json").read_text(encoding="utf-8"))
    assert saved["best_score"] >= 1.0