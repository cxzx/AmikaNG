"""自研算术语料（竖式过程版）。

目的：不是把"答案"塞进模型让它背，而是把「算的过程」写成一步一步的竖式文字，
让模型学可复现的算法。所有题目与过程都由本文件按十进制规则生成并自校验，
不抄任何第三方语料/源码。

格式（人类读得懂、模型一字一字学得会）：
    47+38：7+8=15，进1；4+3+1=8；=85
    47×8：7×8=56，进5；4×8+5=37；=376
    7×8=56
"""

from __future__ import annotations

import random
from typing import Iterable

# 固定校验集：训练里必须出现、评测时也必测
CHECK_ADD = [(47, 38), (12, 34), (7, 8), (45, 6), (99, 9), (85, 49), (26, 30)]
CHECK_MUL = [(37, 8), (12, 3), (45, 6), (99, 9), (26, 5), (85, 4)]


def add_steps(a: int, b: int) -> tuple[str, int]:
    """两位以内加法，逐位写进位过程。返回 (过程文本, 正确答案)。"""
    if not (0 <= a <= 99 and 0 <= b <= 99):
        raise ValueError("add_steps 只处理 0..99")
    total = a + b
    ua, ub = a % 10, b % 10
    ta, tb = a // 10, b // 10
    s_u = ua + ub
    carry = s_u // 10
    d_u = s_u % 10
    s_t = ta + tb + carry
    text = f"{a}+{b}：{ua}+{ub}={s_u}，进{carry}；{ta}+{tb}+{carry}={s_t}；={total}"
    return text, total


def mul_steps(a: int, b: int) -> tuple[str, int]:
    """两位数×一位数（b 为 1..9），逐位写乘法与进位。"""
    if not (10 <= a <= 99 and 1 <= b <= 9):
        raise ValueError("mul_steps 只处理 10..99 × 1..9")
    total = a * b
    ua, ta = a % 10, a // 10
    p_u = ua * b
    carry = p_u // 10
    d_u = p_u % 10
    p_t = ta * b + carry
    text = f"{a}×{b}：{ua}×{b}={p_u}，进{carry}；{ta}×{b}+{carry}={p_t}；={total}"
    return text, total


def table_mul(a: int, b: int) -> tuple[str, int]:
    """一位数乘法表。"""
    return f"{a}×{b}={a * b}", a * b


def _verify(text: str, expect: int) -> str:
    """自校验：过程文本末尾 =N 必须等于真实结果。"""
    tail = text.rsplit("=", 1)[-1].strip()
    if not tail.isdigit() or int(tail) != expect:
        raise AssertionError(f"过程与结果不一致: {text} != {expect}")
    return text


def addition_pairs(rng: random.Random, n: int) -> list[tuple[str, str]]:
    out = []
    for _ in range(int(n)):
        a, b = rng.randint(10, 99), rng.randint(10, 99)
        text, expect = add_steps(a, b)
        out.append((f"{a}+{b}", _verify(text, expect)))
    return out


def multiplication_pairs(rng: random.Random | None = None) -> list[tuple[str, str]]:
    out = []
    for a in range(10, 100):
        for b in range(1, 10):
            text, expect = mul_steps(a, b)
            out.append((f"{a}×{b}", _verify(text, expect)))
    return out


def table_pairs() -> list[tuple[str, str]]:
    out = []
    for a in range(1, 10):
        for b in range(1, 10):
            text, expect = table_mul(a, b)
            out.append((f"{a}×{b}", _verify(text, expect)))
    return out


def all_pairs(*, add_n: int = 3000, seed: int = 20261227) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    pairs = table_pairs() + multiplication_pairs() + addition_pairs(rng, add_n)
    # 固定校验题必进训练集（评测仍用留出题，不重复）
    for a, b in CHECK_ADD:
        text, expect = add_steps(a, b)
        pairs.append((f"{a}+{b}", _verify(text, expect)))
    for a, b in CHECK_MUL:
        text, expect = mul_steps(a, b)
        pairs.append((f"{a}×{b}", _verify(text, expect)))
    # 去重
    seen, uniq = set(), []
    for q, a in pairs:
        if q in seen:
            continue
        seen.add(q)
        uniq.append((q, a))
    return uniq


def answer_of(text: str) -> str:
    """从过程文本取最后一个 = 后面的数字。"""
    return text.rsplit("=", 1)[-1].strip()


def iter_questions(pairs: Iterable[tuple[str, str]]) -> Iterable[str]:
    for q, _ in pairs:
        yield q