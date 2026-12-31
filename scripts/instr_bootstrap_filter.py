# -*- coding: utf-8 -*-
"""指令数据自举筛选闸门（砚舟，2027-01-01）。

流程：种子池读取 -> 候选加载 -> 格式/口吻过滤 -> 去重（精确 + n-gram Jaccard 近重复）
      -> 类别覆盖统计 -> 通过率报告。输出 JSONL 带种子池版本哈希。

用法：
    python scripts/instr_bootstrap_filter.py --seed seeds.jsonl --cand candidates.jsonl \
        --out filtered.jsonl --report report.json
输入 JSONL 每行至少含 {"instruction": str, "category": str}。
未实测：本脚本尚未在真实语料上运行（DUTY-20270101-yanzhou-r2）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path


def load_jsonl(path: str) -> list[dict]:
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"[warn] {path}:{i} JSON 解析失败，跳过：{e}", file=sys.stderr)
    return out


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def valid_format(item: dict) -> bool:
    """格式过滤：必须有非空 instruction 与 category，长度在 [8, 4096]。"""
    ins = item.get("instruction")
    cat = item.get("category")
    if not isinstance(ins, str) or not isinstance(cat, str):
        return False
    return 8 <= len(ins.strip()) <= 4096 and bool(cat.strip())


TONE_BAD = re.compile(r"(作为AI|作为一个AI|我是AI助手|抱歉，我无法|对不起，我不能)")


def valid_tone(item: dict) -> bool:
    """口吻过滤：去掉模型自指/拒答套话，保证统一助手口吻。"""
    ins = item.get("instruction", "")
    return not TONE_BAD.search(ins)


def ngrams(text: str, n: int = 5) -> set[str]:
    toks = re.sub(r"\s+", "", text)
    if len(toks) < n:
        return {toks}
    return {toks[i:i + n] for i in range(len(toks) - n + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def dedup(items: list[dict], threshold: float = 0.7) -> tuple[list[dict], int]:
    """精确去重（instruction 原文）+ 近重复去重（5-gram Jaccard >= threshold）。"""
    seen_exact: set[str] = set()
    kept: list[tuple[dict, set[str]]] = []
    removed = 0
    for it in items:
        ins = it["instruction"].strip()
        if ins in seen_exact:
            removed += 1
            continue
        seen_exact.add(ins)
        g = ngrams(ins)
        if any(jaccard(g, kg) >= threshold for _, kg in kept):
            removed += 1
            continue
        kept.append((it, g))
    return [it for it, _ in kept], removed


def main() -> int:
    ap = argparse.ArgumentParser(description="指令数据自举筛选闸门")
    ap.add_argument("--seed", required=True, help="种子池 JSONL")
    ap.add_argument("--cand", required=True, help="自举候选 JSONL")
    ap.add_argument("--out", default="filtered.jsonl")
    ap.add_argument("--report", default="report.json")
    ap.add_argument("--dup-threshold", type=float, default=0.7)
    args = ap.parse_args()

    seed_ver = sha256_of(args.seed)[:16]
    cand = load_jsonl(args.cand)
    total = len(cand)

    passed_fmt = [it for it in cand if valid_format(it)]
    fmt_drop = total - len(passed_fmt)
    passed_tone = [it for it in passed_fmt if valid_tone(it)]
    tone_drop = len(passed_fmt) - len(passed_tone)
    kept, dup_removed = dedup(passed_tone, args.dup_threshold)

    cat_dist = Counter(it["category"].strip() for it in kept)
    pass_rate = len(kept) / total if total else 0.0

    with open(args.out, "w", encoding="utf-8") as f:
        for it in kept:
            it["seed_pool_version"] = seed_ver
            f.write(json.dumps(it, ensure_ascii=False) + "\n")

    report = {
        "seed_pool_version": seed_ver,
        "candidates_total": total,
        "format_dropped": fmt_drop,
        "tone_dropped": tone_drop,
        "dup_removed": dup_removed,
        "kept": len(kept),
        "pass_rate": round(pass_rate, 4),
        "category_distribution": dict(cat_dist.most_common()),
    }
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
