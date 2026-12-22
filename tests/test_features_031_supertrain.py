import json

from amika_ng import supertrain as st
from amika_ng.selfmodel import distill


def test_teacher_pairs_clean_and_cover_modalities():
    pairs = st.TEACHER_PAIRS
    assert len(pairs) >= 45
    cleaned, stats = distill.clean_pairs(pairs)
    assert len(cleaned) == len(pairs)
    text = "\n".join(q + "\n" + a for q, a in pairs)
    for kw in ("图像", "语音", "记忆", "会议", "字幕", "点击", "情绪", "蒸馏"):
        assert kw in text
    assert "Привет" in text and "ありがとう" in text and "Guten Tag" in text


def test_fit_config_keeps_existing_model_width(tmp_path):
    store = tmp_path / "supermodel"
    store.mkdir()
    (store / "meta.json").write_text(json.dumps({
        "config": {"max_seq": 160, "d_model": 96, "n_layers": 2, "n_heads": 4, "d_ff": 240}
    }), encoding="utf-8")
    cfg = {"selfmodel": {"store_dir": str(store), "model": {"max_seq": 128, "d_model": 64}}}
    out = st._fit_config(cfg)
    assert out["selfmodel"]["model"]["max_seq"] == 160
    assert out["selfmodel"]["model"]["d_model"] == 96
    # 原配置对象不被原地改动
    assert cfg["selfmodel"]["model"]["max_seq"] == 128


def test_supertrain_version_present():
    assert st.SUPERTRAIN_VERSION.startswith("0.31.0")