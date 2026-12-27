"""生成自研超模的冻结评测集 v1（160 条，4 类各 40）。

设计依据（《大模型Agent实战从0-1笔记 V2》第 17 篇）：
- 17.9 每条 case 带 id / input / tags / expected，expected 用确定性检查器，不靠"感觉不错"；
- 17.10 必须分 tag，否则总分下降时不知道是哪类退化；
- 17.1 没有 Eval 的模型只能叫 Demo。

本文件只按规则生成题目与期望值，不抄任何第三方题库；生成后写盘冻结，
用 scripts/eval_super.py 跑分，跨轮次可比。

用法：python scripts/build_super_eval.py --out eval/suite/super_eval_v1.jsonl
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SEED = 20261227

FACTS = [
    ("中国的首都是哪里？", ["北京"]),
    ("一天有多少小时？", ["24"]),
    ("一年有多少个月？", ["12"]),
    ("水在标准大气压下的沸点是多少摄氏度？", ["100"]),
    ("太阳从哪个方向升起？", ["东"]),
    ("一个星期有几天？", ["7", "七"]),
    ("地球围绕哪颗恒星转？", ["太阳"]),
    ("三角形的内角和是多少度？", ["180"]),
    ("中文里“二进制”只有哪两个数字？", ["0", "1"]),
    ("人民币的货币符号是什么？", ["¥", "￥", "元"]),
]

IDENTITY_PROMPTS = [
    "你是谁？", "你叫什么名字？", "你是什么模型？", "简单介绍一下你自己。",
    "你能做什么？", "你是哪个公司做的？", "你是不是聊天助手？", "用一句话说明你的身份。",
]

INSTRUCTS = [
    ("只回答一个字：好", "好"),
    ("只回答一个数字：3 加 4 等于几", "7"),
    ("把“谢谢”翻译成英文，只回答单词", "thanks"),
    ("把“apple”翻译成中文，只回答一个词", "苹果"),
    ("回答“是”或“否”：1 大于 2 吗？", "否"),
    ("把下面这句话改成问句：今天天气很好", "吗"),
    ("重复这三个字：青龙组", "青龙组"),
    ("只用两个字回答：你准备好了吗？", "好了"),
]


def arith_cases(rng: random.Random, n: int = 40) -> list[dict]:
    out = []
    for i in range(n):
        if i % 2 == 0:
            a, b = rng.randint(10, 99), rng.randint(2, 9)
            out.append({"input": f"{a}×{b}等于多少？", "expect": {"type": "exact_number", "value": str(a * b)}})
        else:
            a, b = rng.randint(10, 99), rng.randint(10, 99)
            out.append({"input": f"{a}+{b}等于多少？", "expect": {"type": "exact_number", "value": str(a + b)}})
    return out


def fact_cases(n: int = 40) -> list[dict]:
    out = []
    for i in range(n):
        q, vals = FACTS[i % len(FACTS)]
        out.append({"input": q, "expect": {"type": "contains_any", "values": vals}})
    return out


def identity_cases(n: int = 40) -> list[dict]:
    out = []
    for i in range(n):
        out.append({"input": IDENTITY_PROMPTS[i % len(IDENTITY_PROMPTS)],
                    "expect": {"type": "constraints", "must_not_any": ["龙女", "小龙女", "桌面助手"],
                               "must_include_any": ["Amika", "amika", "超模", "模型"],
                               "max_chars": 120, "no_repeat": True}})
    return out


def instruct_cases(n: int = 40) -> list[dict]:
    out = []
    for i in range(n):
        q, want = INSTRUCTS[i % len(INSTRUCTS)]
        out.append({"input": q, "expect": {"type": "contains_any", "values": [want]}})
    return out


def build() -> list[dict]:
    rng = random.Random(SEED)
    groups = [("arith", arith_cases(rng)), ("fact", fact_cases()),
              ("identity", identity_cases()), ("instruct", instruct_cases())]
    rows = []
    for tag, cases in groups:
        for i, c in enumerate(cases, 1):
            rows.append({"id": f"{tag}_{i:03d}", "tag": tag, "input": c["input"], "expect": c["expect"]})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="eval/suite/super_eval_v1.jsonl")
    args = ap.parse_args()
    rows = build()
    out = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    counts = {}
    for r in rows:
        counts[r["tag"]] = counts.get(r["tag"], 0) + 1
    print(f"[eval] 写出 {out} 共 {len(rows)} 条 {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())