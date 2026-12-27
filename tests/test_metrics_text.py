"""自研指标（BLEU / 词级 F1 / 精确匹配）与采样策略的回归测试。"""
from __future__ import annotations

from amika_ng.selfmodel.backend import resolve_sampling
from amika_ng.selfmodel.metrics_text import bleu, corpus_bleu, exact_match, ngram_counts, token_f1, tokenize


def test_tokenize_char_and_word_modes():
    assert tokenize("你好 世界") == ["你", "好", "世", "界"]
    assert tokenize("你好 世界", mode="word") == ["你好", "世界"]
    assert tokenize("") == []


def test_ngram_counts():
    assert ngram_counts(list("abc"), 2) == {("a", "b"): 1, ("b", "c"): 1}


def test_bleu_perfect_and_zero():
    assert bleu("75", "75") == 1.0            # 有效阶数处理：2 字答案也能满分
    assert bleu("75", "") == 0.0
    assert bleu("75", "19 × 1 = 48") == 0.0
    # 答得太短只扣简洁惩罚，不该判 0
    short = bleu("一二三四五六七八", "一二三四")
    assert 0.0 < short < 1.0
    # 多出参考里没有的字（n-gram 精度为 0）就该判 0，这是 BLEU 的原始定义
    assert bleu("75", "75 元") == 0.0


def test_bleu_partial_credit_is_between_zero_and_one():
    score = bleu("一二三四五六七八", "一二三四九九十十")
    assert 0.0 < score < 1.0


def test_token_f1_symmetry_and_bounds():
    assert token_f1("75", "75") == 1.0
    assert token_f1("75", "") == 0.0
    a = token_f1("一二三四", "一二xx")
    b = token_f1("一二xx", "一二三四")
    assert a == b and 0.0 < a < 1.0


def test_exact_match():
    assert exact_match("75", " 75 ") == 1.0
    assert exact_match("75", "76") == 0.0


def test_corpus_bleu_aggregates():
    pairs = [("75", "75"), ("12", "12")]
    assert corpus_bleu(pairs) == 1.0
    assert corpus_bleu([("75", "19"), ("12", "13")]) == 0.0


def test_resolve_sampling_greedy_when_zero():
    """显式 temperature=0 必须是真贪心，否则评测不可复现。"""
    t, k, p, rp = resolve_sampling(0.0, None, None, None, {})
    assert t == 0.0 and k == 1 and p == 1.0
    assert 1.0 <= rp <= 1.3


def test_resolve_sampling_clamps_defaults():
    t, k, p, rp = resolve_sampling(None, None, None, None, {})
    assert 0.05 <= t <= 0.45 and 1 <= k <= 20 and 0.5 <= p <= 0.9
    t2, _, p2, _ = resolve_sampling(0.9, 999, 1.0, 5.0, {})
    assert t2 == 0.45 and p2 == 0.9


def test_resolve_sampling_respects_config():
    t, k, p, _ = resolve_sampling(None, None, None, None,
                                  {"temperature": 0.2, "top_k": 7, "top_p": 0.7})
    assert (t, k, p) == (0.2, 7, 0.7)