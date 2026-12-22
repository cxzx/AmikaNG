"""阶段 6：上下文声学模型 + 更大声码器测试（小语料快速 smoke）。"""
from __future__ import annotations

import json
from pathlib import Path

import amika_ng.selfmodel.speech_corpus as sc
import amika_ng.selfmodel.speech_pro as sp


def test_pro_features_shape_and_context_differ():
    units = sc.sp.text_units("你好，我是小龙女。")
    f0 = sp.pro_features(units, 0, 0.0, None)
    f1 = sp.pro_features(units, min(1, len(units) - 1), 0.5, None)
    assert f0.shape == (sp.FEAT_DIM,)
    assert sp.FEAT_DIM == sp.CONTEXT_DIM + 3 + sc.VOICE_DIM
    assert not (f0 == f1).all()


def test_stage6_train_load_synth(tmp_path: Path):
    corpus = tmp_path / "corpus"
    sc.build_demo_corpus(corpus, n_texts=1)
    out = tmp_path / "pro"
    meta = sp.train_pro_speech(corpus, out, epochs=1, verbose=False)
    assert meta["version"] == "0.25.0-stage6"
    assert meta["feat_dim"] == sp.FEAT_DIM
    assert (out / sp.WEIGHTS_FILE).is_file()
    assert (out / sp.META_FILE).is_file()
    st = sp.pro_speech_status(out / sp.WEIGHTS_FILE)
    assert st["ok"] is True and st["engine"] == "amika-self-speech-pro"
    model = sp.AmikaSpeechPro(weights_path=out / sp.WEIGHTS_FILE)
    wav = model.synthesize_samples("你好", "zh-CN", voice="longnv")
    assert wav.size > 1000
    assert float(sp.np.max(sp.np.abs(wav))) > 0.01
    assert bool(sp.np.all(sp.np.isfinite(wav)))
    p = model.synthesize("你好", "zh-CN", out_wav=tmp_path / "demo.wav", voice="longnv")
    assert p.is_file() and p.stat().st_size > 1000
    saved = json.loads((out / sp.META_FILE).read_text(encoding="utf-8"))
    assert saved["used_demo_corpus"] is True
def test_ja_lang_frontend_uses_kana_not_chinese_pinyin():
    units = sc.sp.text_units("夢を見る、水井。", "ja-JP")
    kana = [u for u in units if not u.get("pause")]
    assert len(kana) >= 6
    assert all(u["ch"] in sc.sp._KANA_ROWS or u["ch"] == "ん" for u in kana)
    assert any(u["vowel"] in {"a", "i", "u", "e", "o"} for u in kana)
