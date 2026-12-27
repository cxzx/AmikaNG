"""自研答案后处理（格式层）的回归测试：只准整理，不准编内容、不准改身份。"""
from __future__ import annotations

from amika_ng.selfmodel.postprocess import (collapse_repetition, dedupe_candidates, filter_by_confidence,
                                            gibberish_ratio, has_ngram_repetition, normalize_text,
                                            postprocess, vote_merge)


def test_normalize_collapses_whitespace_and_punct_runs():
    assert normalize_text("你好   世界") == "你好 世界"
    assert normalize_text("真的吗？？？？") == "真的吗？"
    assert normalize_text("a\tb") == "a b"


def test_normalize_drops_control_chars_but_keeps_words():
    s = "我是\x00Amika\x07模型"
    out = normalize_text(s)
    assert "\x00" not in out and "\x07" not in out
    assert "我是" in out and "Amika" in out and "模型" in out


def test_collapse_repetition_reduces_stutter():
    text = "我我我我我是模型"
    out, hits = collapse_repetition(text, keep=2)
    assert hits >= 1
    assert out.count("我") < text.count("我")


def test_collapse_repetition_leaves_normal_text_untouched():
    text = "25×3等于75"
    out, hits = collapse_repetition(text)
    assert out == text and hits == 0


def test_has_ngram_repetition_detects_degenerate_output():
    assert has_ngram_repetition("的的的的的的")
    assert not has_ngram_repetition("答案是 75")


def test_gibberish_ratio_flags_private_use_chars():
    assert gibberish_ratio("正常中文回答") == 0.0
    assert gibberish_ratio("\ue000\ue001") > 0.9


def test_dedupe_and_confidence_filter():
    cands = ["75", "75 ", "7 5", "76"]
    assert dedupe_candidates(cands) == ["75", "7 5", "76"]
    kept, dropped = filter_by_confidence(["75", "7 5"], [0.9, 0.1], threshold=0.3)
    assert kept == ["75"] and dropped == 1


def test_vote_merge_prefers_majority_then_shorter():
    assert vote_merge(["75", "75", "7 5"]) == "75"
    assert vote_merge(["答案 75", "75"]) == "75"      # 平票取更短
    assert vote_merge([]) is None


def test_postprocess_never_invents_content():
    """核心红线：后处理不得新增任何原始输出里没有的字符（除压缩/截断/清空）。"""
    raw = "我是 一一一个模型的的的的的的"
    out = postprocess(raw)
    src_chars = set(raw)
    assert all(ch in src_chars or ch == " " for ch in out["text"])


def test_postprocess_reports_actions_and_flags():
    out = postprocess("的的的的的的的的", max_chars=200)
    assert "repetition" in out["flags"]
    assert any(a.startswith("collapse_repeat") for a in out["actions"])


def test_postprocess_truncates_and_marks_too_long():
    long_text = "".join(chr(0x4E00 + i % 800) for i in range(300))   # 不重复的长文本
    out = postprocess(long_text, max_chars=50)
    assert len(out["text"]) == 50
    assert "too_long" in out["flags"]
    assert any(a.startswith("truncate") for a in out["actions"])


def test_postprocess_drops_gibberish_instead_of_faking_answer():
    out = postprocess("\ue000\ue001\ue002\ue003")
    assert out["text"] == ""
    assert "gibberish" in out["flags"] and "empty" in out["flags"]


def test_postprocess_keeps_number_answers_intact():
    out = postprocess("75")
    assert out["text"] == "75"
    assert out["actions"] == [] or out["actions"] == ["normalize"]