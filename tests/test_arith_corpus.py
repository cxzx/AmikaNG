"""自研算术语料的自校验测试（不依赖模型、不抄第三方）。

盯三件事：
1. 生成的过程文本末位数字必须等于真实结果（自校验 _verify 会抛错）；
2. 竖式过程里的每一步进位都必须对得上；
3. all_pairs() 产出去重、覆盖乘法表与固定校验题。
"""

from __future__ import annotations

import random

import pytest

from amika_ng.selfmodel.arith_corpus import (CHECK_ADD, CHECK_MUL, add_steps, all_pairs, answer_of,
                                             hard_add_pairs, mul_steps, table_mul, three_add_steps,
                                             triple_pairs, zero_tens_pairs)


@pytest.mark.parametrize("a,b", [(47, 38), (12, 34), (99, 9), (0, 0), (10, 90)])
def test_add_steps_correct(a, b):
    text, expect = add_steps(a, b)
    assert expect == a + b
    assert answer_of(text) == str(a + b)
    # 十位那一行（第二段）必须等于结果的高位（含进位后的正确值）
    tail = text.split("；")[1]
    assert tail.split("=")[-1] == str((a + b) // 10)


@pytest.mark.parametrize("a,b", [(37, 8), (12, 3), (99, 9)])
def test_mul_steps_correct(a, b):
    text, expect = mul_steps(a, b)
    assert expect == a * b
    assert answer_of(text) == str(a * b)


def test_mul_steps_rejects_single_digit_multiplicand():
    with pytest.raises(ValueError):
        mul_steps(7, 8)


def test_table_has_81_facts():
    facts = {text: a for text, a in (table_mul(i, j) for i in range(1, 10) for j in range(1, 10))}
    assert len(facts) == 81
    assert facts["7×8=56"] == 56
    assert answer_of("7×8=56") == "56"


def test_all_pairs_unique_and_covers_checks():
    pairs = all_pairs(add_n=50, seed=1)
    assert len({q for q, _ in pairs}) == len(pairs)
    questions = {q for q, _ in pairs}
    for a, b in CHECK_ADD:
        assert f"{a}+{b}" in questions
    for a, b in CHECK_MUL:
        assert f"{a}×{b}" in questions


def test_random_addition_never_lies():
    rng = random.Random(7)
    for _ in range(200):
        a, b = rng.randint(0, 99), rng.randint(0, 99)
        text, expect = add_steps(a, b)
        assert int(answer_of(text)) == a + b == expect
@pytest.mark.parametrize("a,b", [(123, 456), (999, 999), (100, 900)])
def test_three_add_steps_correct(a, b):
    text, expect = three_add_steps(a, b)
    assert expect == a + b
    assert answer_of(text) == str(a + b)
    assert text.count("进") >= 1


def test_hard_and_zero_pairs_are_valid():
    rng = random.Random(3)
    for q, a in hard_add_pairs(rng, 20) + zero_tens_pairs(rng, 20):
        left, right = q.split("+")
        assert int(answer_of(a)) == int(left) + int(right)


def test_triple_pairs_length_matches_request():
    rng = random.Random(5)
    assert len(triple_pairs(rng, 15)) == 15
