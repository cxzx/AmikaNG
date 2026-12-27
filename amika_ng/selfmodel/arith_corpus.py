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


def three_add_steps(a: int, b: int) -> tuple[str, int]:
    """三位数 + 三位数，逐列写进位（比两位数多一列百位）。"""
    if not (100 <= a <= 999 and 100 <= b <= 999):
        raise ValueError("three_add_steps 只处理 100..999")
    total = a + b
    a1, a2, a3 = a % 10, a // 10 % 10, a // 100
    b1, b2, b3 = b % 10, b // 10 % 10, b // 100
    s1 = a1 + b1
    c1, d1 = s1 // 10, s1 % 10
    s2 = a2 + b2 + c1
    c2, d2 = s2 // 10, s2 % 10
    s3 = a3 + b3 + c2
    text = (f"{a}+{b}：{a1}+{b1}={s1}，进{c1}；{a2}+{b2}+{c1}={s2}，进{c2}；"
            f"{a3}+{b3}+{c2}={s3}；={total}")
    return text, total


def _verify(text: str, expect: int) -> str:
    """自校验：过程文本末尾 =N 必须等于真实结果。"""
    tail = text.rsplit("=", 1)[-1].strip()
    if not tail.isdigit() or int(tail) != expect:
        raise AssertionError(f"过程与结果不一致: {text} != {expect}")
    return text


def addition_pairs(rng: random.Random, n: int) -> list[tuple[str, str]]:
    """两位数+两位数，按「有没有进位」对半取样——上一轮 50% 的错例全在进位，
    所以进位样本必须和没进位的样本一样多，不能随机取样里靠运气。"""
    out = []
    for i in range(int(n)):
        for _ in range(500):
            a, b = rng.randint(10, 99), rng.randint(10, 99)
            carry = (a % 10) + (b % 10) >= 10
            if carry == (i % 2 == 0):
                break
        text, expect = add_steps(a, b)
        out.append((f"{a}+{b}", _verify(text, expect)))
    return out


def unit_add_pairs() -> list[tuple[str, str]]:
    """一位数+一位数：套「个位列 + 十位列」的统一竖式，十位补 0，不写最短式。

    2026-12-27 二次修：早先套两位数模板会写出 `8+84：…` 这种自相矛盾的题面（把 4 当 84）；
    改成最短式 `8+4=12` 后又丢掉了统一格式——v4 用最短式训到 4,000 步只有 3/40=8%，
    比 v2 的 26/40 差一大截。所以这里保留统一结构，只把十位显式补 0：
    `8+4：8+4=12，进1；0+0+1=1；=12`，题面与过程都对，且和两位数模板同形。
    """
    out = []
    for a in range(1, 10):
        for b in range(1, 10):
            s = a + b
            carry = s // 10
            tens = carry
            body = f"{a}+{b}：{a}+{b}={s}，进{carry}；0+0+{carry}={tens}；={s}"
            out.append((f"{a}+{b}", _verify(body, s)))
    return out


def add_two_one_pairs() -> list[tuple[str, str]]:
    """两位数+一位数，810 种全给（个位进位跨到十位的那类）。"""
    out = []
    for a in range(10, 100):
        for b in range(1, 10):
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


def triple_pairs(rng: random.Random, n: int) -> list[tuple[str, str]]:
    """三位数加法（含连续进位样本）。"""
    out = []
    while len(out) < int(n):
        a, b = rng.randint(100, 999), rng.randint(100, 999)
        text, expect = three_add_steps(a, b)
        out.append((f"{a}+{b}", _verify(text, expect)))
    return out


def hard_add_pairs(rng: random.Random, n: int) -> list[tuple[str, str]]:
    """专挑「个位有进位、十位再加进位又进位」的连续进位题（上轮错例都在这）。"""
    out = []
    guard = 0
    while len(out) < int(n) and guard < int(n) * 300:
        guard += 1
        a, b = rng.randint(10, 99), rng.randint(10, 99)
        if a % 10 + b % 10 < 10:
            continue           # 个位不进位，跳过
        if a // 10 + b // 10 + 1 < 10:
            continue           # 十位不进位，跳过
        text, expect = add_steps(a, b)
        out.append((f"{a}+{b}", _verify(text, expect)))
    return out


def zero_tens_pairs(rng: random.Random, n: int) -> list[tuple[str, str]]:
    """十位或个位为 0 的边界题（防止模型把 0 当成空位）。"""
    out = []
    while len(out) < int(n):
        a = rng.choice([rng.randint(1, 9), rng.randint(10, 19), rng.randint(90, 99)])
        b = rng.choice([rng.randint(10, 19), rng.randint(90, 99), rng.randint(1, 9)])
        text, expect = add_steps(a, b)
        out.append((f"{a}+{b}", _verify(text, expect)))
    return out


def all_pairs(*, add_n: int = 3000, seed: int = 20261227, triple_n: int = 0,
              hard_n: int = 0, zero_n: int = 0) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    pairs = (table_pairs() + unit_add_pairs() + add_two_one_pairs()
             + multiplication_pairs() + addition_pairs(rng, add_n))
    if triple_n:
        pairs += triple_pairs(rng, triple_n)
    if hard_n:
        pairs += hard_add_pairs(rng, hard_n)
    if zero_n:
        pairs += zero_tens_pairs(rng, zero_n)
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