# -*- coding: utf-8 -*-
"""编程微语料构建器（clean-room 自写模板，无第三方源码/题库）。

生成 P1 小模型可训练的 {"prompt","response"} 对：涵盖函数实现与常见
Python 小题；固定评测题 prompt 不进入训练集，避免评测泄漏。
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# (函数名, 说明, 参考实现, 分类)
SPECS = [
    ("add", "返回 a 与 b 的和", "def add(a, b):\n    return a + b\n", "arithmetic"),
    ("subtract", "返回 a 减去 b 的差", "def subtract(a, b):\n    return a - b\n", "arithmetic"),
    ("multiply", "返回 a 与 b 的积", "def multiply(a, b):\n    return a * b\n", "arithmetic"),
    ("is_even", "n 为偶数时返回 True，否则返回 False", "def is_even(n):\n    return n % 2 == 0\n", "condition"),
    ("maximum", "返回两个数中较大的那个", "def maximum(a, b):\n    return a if a >= b else b\n", "condition"),
    ("absolute", "返回数字 x 的绝对值", "def absolute(x):\n    return x if x >= 0 else -x\n", "condition"),
    ("clamp", "把 x 限制在 [lo, hi] 区间内", "def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n", "condition"),
    ("reverse_text", "返回反转后的字符串", "def reverse_text(s):\n    return s[::-1]\n", "string"),
    ("count_char", "统计字符 ch 在字符串 s 中出现的次数", "def count_char(s, ch):\n    return s.count(ch)\n", "string"),
    ("is_palindrome", "判断字符串 s 是否为回文", "def is_palindrome(s):\n    return s == s[::-1]\n", "string"),
    ("count_vowels", "统计字符串中英文字母 aeiou 的出现次数，不区分大小写", "def count_vowels(s):\n    return sum(1 for c in s.lower() if c in 'aeiou')\n", "string"),
    ("sum_list", "返回列表 nums 中所有数字之和，空列表返回 0", "def sum_list(nums):\n    return sum(nums)\n", "list"),
    ("min_list", "返回列表 nums 中的最小值", "def min_list(nums):\n    return min(nums)\n", "list"),
    ("filter_even", "返回列表 nums 中的所有偶数", "def filter_even(nums):\n    return [x for x in nums if x % 2 == 0]\n", "list"),
    ("unique_list", "按首次出现顺序返回去重后的列表", "def unique_list(nums):\n    out = []\n    for x in nums:\n        if x not in out:\n            out.append(x)\n    return out\n", "list"),
    ("first_element", "返回列表 nums 的第一个元素，空列表返回 None", "def first_element(nums):\n    return nums[0] if nums else None\n", "list"),
    ("last_element", "返回列表 nums 的最后一个元素，空列表返回 None", "def last_element(nums):\n    return nums[-1] if nums else None\n", "list"),
    ("factorial", "返回 n 的阶乘，0 的阶乘为 1", "def factorial(n):\n    out = 1\n    for i in range(2, n + 1):\n        out *= i\n    return out\n", "recursion"),
    ("gcd", "返回两个正整数的最大公约数", "def gcd(a, b):\n    while b:\n        a, b = b, a % b\n    return a\n", "math"),
    ("power", "返回 base 的 exp 次方", "def power(base, exp):\n    return base ** exp\n", "math"),
]

TEMPLATES = [
    "请用 Python 实现函数 {name}：{desc}。只输出代码。",
    "用 Python 写一个函数 {name}，功能是{desc}。",
    "编写 Python 函数 {name}，要求：{desc}。",
    "请给出 Python 代码：定义 {name}，{desc}。",
    "实现 {name} 函数（Python），{desc}。只返回代码。",
    "写一段 Python，定义 {name}，满足：{desc}。",
    "用 Python 定义 {name}：{desc}。",
    "请输出 {name} 的 Python 实现，{desc}。",
]


def build_rows():
    rows = []
    for name, desc, code, cat in SPECS:
        for tmpl in TEMPLATES:
            rows.append({
                "prompt": tmpl.format(name=name, desc=desc),
                "response": code,
                "source": "coding_micro",
                "category": cat,
            })
    # 常见边界/修复题：给错误实现，要求修好（仍为自写模板）。
    fixes = [
        ("修复 Python 函数 add：def add(a, b): return a - b，使其返回两数之和。只输出代码。",
         "def add(a, b):\n    return a + b\n"),
        ("修复 Python 函数 is_even：def is_even(n): return n % 2 == 1，使偶数返回 True。只输出代码。",
         "def is_even(n):\n    return n % 2 == 0\n"),
        ("修复 Python 函数 reverse_text：def reverse_text(s): return s，使其返回反转字符串。只输出代码。",
         "def reverse_text(s):\n    return s[::-1]\n"),
        ("修复 Python 函数 sum_list：def sum_list(nums): return 0，使其返回列表元素之和。只输出代码。",
         "def sum_list(nums):\n    return sum(nums)\n"),
    ]
    for p, r in fixes:
        rows.append({"prompt": p, "response": r, "source": "coding_micro_fix", "category": "bugfix"})
    return rows


def load_jsonl(path: Path):
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--val-ratio", type=float, default=0.1)
    ap.add_argument("--replay-seed", default=str(ROOT / "tools/p1/seed_corpus.jsonl"))
    ap.add_argument("--coding-repeat", type=int, default=3,
                    help="编程样本在混合训练集中的重复倍数（提高代码占比）")
    ap.add_argument("--replay-repeat", type=int, default=1)
    a = ap.parse_args()

    rows = build_rows()
    rng = random.Random(a.seed)
    rng.shuffle(rows)
    n_val = max(8, int(len(rows) * a.val_ratio))
    val, train = rows[:n_val], rows[n_val:]
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def dump(name, data):
        (out / name).write_text(
            "\n".join(json.dumps({k: r[k] for k in ("prompt", "response")}, ensure_ascii=False)
                      for r in data) + "\n", encoding="utf-8")

    dump("coding_train.jsonl", train)
    dump("coding_val.jsonl", val)
    replay = load_jsonl(Path(a.replay_seed))
    mixed = []
    for _ in range(max(1, int(a.coding_repeat))):
        mixed.extend({"prompt": r["prompt"], "response": r["response"]} for r in train)
    n_coding_mixed = len(mixed)
    for _ in range(max(0, int(a.replay_repeat))):
        mixed.extend({"prompt": r.get("prompt", ""), "response": r.get("response", "")}
                     for r in replay if r.get("prompt") and r.get("response"))
    rng.shuffle(mixed)
    dump("coding_train_mixed.jsonl", mixed)
    summary = {
        "total": len(rows), "train": len(train), "val": len(val),
        "coding_repeat": max(1, int(a.coding_repeat)),
        "coding_mixed": n_coding_mixed,
        "replay": len(replay) * max(0, int(a.replay_repeat)),
        "mixed_train": len(mixed),
        "categories": dict(Counter(r["category"] for r in rows)),
        "note": "clean-room 自写微语料；固定评测题 prompt 独立于训练模板。",
    }
    (out / "coding_corpus_meta.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
