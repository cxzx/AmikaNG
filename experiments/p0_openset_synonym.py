# -*- coding: utf-8 -*-
"""T232：L3 同义改写题面（不是删字）——度量语义泛化，而不是错别字鲁棒性。

结论先行：
  1) 原 L3（删 35% 字符）只测「改写/错别字鲁棒性」，不能对外报成语义泛化；
  2) 本脚本对 33 项留出能力生成三类同义改写请求：
       - swap_verb   ：换动词（做/搞/生成/整理/帮我把…弄…）
       - swap_domain ：换领域词（把「图像超分」说成「把模糊照片放大清楚」）
       - colloquial  ：口语化（「我那破图糊得不行，帮我弄清晰点」）
  3) 用与 p0_openset_router.py 相同的闭集/开放集/混合三路路由，报 top1 与 abstain 率；
  4) 禁止为了让分数好看而改题面或改注册表描述——改写规则与映射表全部显式写在本文件里。

用法：
  python experiments/p0_openset_synonym.py [--seed 42] [--holdout-ratio 0.2]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.capability_router import (
    TRAIN_TEMPLATES, load_capabilities, examples_for, train_router,
)
from amika_ng.selfmodel.capability_openset import OpenSetRouter, HybridRouter


# ---- 同义改写规则（纯规则，可复现；不调模型） ----

# 换动词：把请求模板里的动词替换成同义说法
VERB_SWAPS = {
    "生成": ["做", "搞", "弄一个", "帮我出"],
    "整理": ["归置", "收拾", "梳理"],
    "分析": ["看看", "瞅瞅", "研究一下"],
    "转换": ["转成", "换成", "变成"],
    "提取": ["抽出来", "拎出来", "摘出来"],
    "识别": ["认出来", "看出来", "判断"],
    "翻译": ["转成中文", "换成英文", "译一下"],
    "优化": ["改好一点", "调一调", "提升一下"],
    "检测": ["查一下", "看看有没有", "检查"],
    "推荐": ["给点建议", "挑几个", "安利"],
}

# 换领域词：把专业说法换成口语描述
DOMAIN_SWAPS = {
    "图像超分": "把模糊照片放大清楚",
    "语音识别": "把说的话转成文字",
    "情感分析": "看看这段话是夸还是骂",
    "文本摘要": "把长文章缩成几句话",
    "目标检测": "在照片里框出东西",
    "机器翻译": "把一种语言换成另一种",
    "语音合成": "把文字念出来",
    "光学字符识别": "把图片里的字认出来",
    "命名实体识别": "把人名地名挑出来",
    "问答系统": "问它问题让它答",
    "文本分类": "给文章贴个标签",
    "数据清洗": "把脏数据收拾干净",
    "表格提取": "从表格里把数抠出来",
}

# 口语化前后缀
COLLOQUIAL_PREFIX = ["", "麻烦", "帮我", "能不能", "那个，", "我这有个事，"]
COLLOQUIAL_SUFFIX = ["", "呗", "一下", "行吗", "谢谢", "拜托了"]


def make_synonym_prompts(caps, templates, seed: int = 42):
    """对每项能力 × 每个模板，生成三类同义改写题面。"""
    rng = random.Random(seed)
    rows = []
    for cap in caps:
        desc = str(cap.get("desc") or cap.get("name") or "").strip()
        name = cap["name"]
        for t in templates:
            base = t.format(desc=desc)
            # 1) 换动词
            v_syn = base
            for v, alts in VERB_SWAPS.items():
                if v in base:
                    v_syn = base.replace(v, rng.choice(alts), 1)
                    break
            rows.append({"prompt": v_syn, "capability": name,
                         "category": cap.get("category", ""),
                         "kind": "swap_verb", "rule_hit": v_syn != base,
                         "base": base})
            # 2) 换领域词
            d_syn = base
            hit_domain = False
            for k, v in DOMAIN_SWAPS.items():
                if k in base:
                    d_syn = base.replace(k, v, 1)
                    hit_domain = True
                    break
            rows.append({"prompt": d_syn, "capability": name,
                         "category": cap.get("category", ""),
                         "kind": "swap_domain", "rule_hit": hit_domain,
                         "base": base})
            # 3) 口语化
            c_syn = rng.choice(COLLOQUIAL_PREFIX) + base + rng.choice(COLLOQUIAL_SUFFIX)
            rows.append({"prompt": c_syn, "capability": name,
                         "category": cap.get("category", ""),
                         "kind": "colloquial",
                         "rule_hit": c_syn != base, "base": base})
    return rows


def split_caps(caps, ratio, seed):
    idx = list(range(len(caps)))
    random.Random(seed).shuffle(idx)
    n_hold = max(1, int(round(len(caps) * ratio)))
    hold = set(idx[:n_hold])
    return ([c for i, c in enumerate(caps) if i not in hold],
            [c for i, c in enumerate(caps) if i in hold])


def eval_rows(rows, closed, openr, hybrid, abstain_threshold: float = 0.0):
    """对一组题面跑三路路由，报 top1 与 abstain 率。"""
    n = max(1, len(rows))
    res = {"n": len(rows), "rule_hit": 0,
           "closed_top1": 0, "openset_top1": 0, "hybrid_top1": 0,
           "closed_abstain": 0, "openset_abstain": 0, "hybrid_abstain": 0}
    for r in rows:
        res["rule_hit"] += int(bool(r.get("rule_hit")))
        # 闭集：永远不 abstain
        c_pred = closed.predict_topk(r["prompt"], 1)[0]["capability"]
        res["closed_top1"] += int(c_pred == r["capability"])
        # 开放集
        o = openr.route(r["prompt"])
        if o.get("abstain"):
            res["openset_abstain"] += 1
        else:
            res["openset_top1"] += int(o.get("capability") == r["capability"])
        # 混合
        h = hybrid.route(r["prompt"])
        if h.get("abstain"):
            res["hybrid_abstain"] += 1
        else:
            res["hybrid_top1"] += int(h.get("capability") == r["capability"])
    return {
        "n": res["n"],
        "rule_hit_rate": round(res["rule_hit"] / n, 4),
        "closed_top1": round(res["closed_top1"] / n, 4),
        "openset_top1": round(res["openset_top1"] / n, 4),
        "hybrid_top1": round(res["hybrid_top1"] / n, 4),
        "openset_abstain_rate": round(res["openset_abstain"] / n, 4),
        "hybrid_abstain_rate": round(res["hybrid_abstain"] / n, 4),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout-ratio", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--epochs", type=int, default=240)
    ap.add_argument("--out", default=str(ROOT / "experiments" / "p0_openset_synonym_results.json"))
    a = ap.parse_args()

    caps = load_capabilities()
    train_caps, hold_caps = split_caps(caps, a.holdout_ratio, a.seed)
    train_ex = examples_for(train_caps, TRAIN_TEMPLATES)

    t0 = time.time()
    closed, info = train_router(train_ex, epochs=a.epochs, seed=a.seed, verbose=False)
    openr = OpenSetRouter(caps)
    hybrid = HybridRouter(closed, openr)

    # 只在留出能力上做同义改写（L3 语义泛化）
    syn_rows = make_synonym_prompts(hold_caps, TRAIN_TEMPLATES, a.seed)
    by_kind = {}
    for k in ("swap_verb", "swap_domain", "colloquial"):
        by_kind[k] = [r for r in syn_rows if r["kind"] == k]
    overall = eval_rows(syn_rows, closed, openr, hybrid)

    # 失败样例抽样（开放集与混合分别取前 20 条错例）
    fails = []
    for r in syn_rows:
        o = openr.route(r["prompt"])
        if o.get("abstain") or o.get("capability") != r["capability"]:
            fails.append({"kind": r["kind"], "gold": r["capability"],
                          "pred": o.get("capability"), "abstain": bool(o.get("abstain")),
                          "prompt": r["prompt"][:80], "rule_hit": r["rule_hit"]})
    fails = fails[:20]

    doc = {
        "ok": True,
        "kind": "p0_openset_synonym",
        "generated_at": time.strftime("%F %T"),
        "setup": {"capabilities": len(caps), "train_caps": len(train_caps),
                  "holdout_caps": len(hold_caps), "seed": a.seed, "epochs": a.epochs,
                  "elapsed_sec": round(time.time() - t0, 1),
                  "closed_train_info": info},
        "overall_on_holdout_synonym": overall,
        "by_kind": {k: eval_rows(v, closed, openr, hybrid) for k, v in by_kind.items()},
        "failure_samples": fails,
        "note": "rule_hit_rate=0 表示该能力未命中改写映射表，题面几乎未变，分数偏乐观；"
                "对外报数时应只看 rule_hit_rate 高的子集，或补映射表后重跑。",
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(doc, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
