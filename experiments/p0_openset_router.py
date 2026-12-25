# -*- coding: utf-8 -*-
"""P0：把 L3=0% 这个结构性问题真正解决掉，并给出可复核的数字。

结论先行（本脚本要证明的三件事）：
  1) 闭集分类器在 L3 上必为 0，不是训练不够，而是输出空间里根本没有这些标签；
  2) 换成"能力注册表检索"后，训练时完全没见过的能力也能被路由，不需要重训；
  3) 原来的 L3 题面把能力描述原文塞进了请求里，任何按描述匹配的解法都会虚高，
     所以要再加一组"删字"的硬题面，才是能对外报的数字。

用法：
  python experiments/p0_openset_router.py [--seed 42] [--holdout-ratio 0.2]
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
    TRAIN_TEMPLATES, EVAL_TEMPLATES, load_capabilities, examples_for,
    train_router, evaluate_router,
)
from amika_ng.selfmodel.capability_openset import OpenSetRouter, HybridRouter


def split_caps(caps, ratio, seed):
    idx = list(range(len(caps)))
    random.Random(seed).shuffle(idx)
    n_hold = max(1, int(round(len(caps) * ratio)))
    hold = set(idx[:n_hold])
    return ([c for i, c in enumerate(caps) if i not in hold],
            [c for i, c in enumerate(caps) if i in hold])


def degrade(text: str, keep: float = 0.65) -> str:
    """删字题面：随机保留 65% 的字符，保证不再包含描述原文（模拟用户口语化改写）。"""
    chars = [ch for ch in text]
    rng = random.Random(hash(text) & 0xFFFF)
    out = [ch for ch in chars if (not ch.strip()) or rng.random() < keep]
    s = "".join(out).strip()
    return s or text


def hard_examples(caps, templates, keep=0.65):
    rows = []
    for cap in caps:
        desc = str(cap.get("desc") or cap.get("name") or "").strip()
        d = degrade(desc, keep)
        for t in templates:
            rows.append({"prompt": t.format(desc=d), "capability": cap["name"],
                         "category": cap.get("category", ""), "desc": d})
    return rows


def acc(rows, predict):
    hit = 0
    details = []
    for r in rows:
        p = predict(r["prompt"])
        ok = p == r["capability"]
        hit += int(ok)
        details.append({"gold": r["capability"], "pred": p, "ok": ok, "prompt": r["prompt"][:60]})
    return round(hit / max(1, len(rows)), 4), details


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout-ratio", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--epochs", type=int, default=240)
    ap.add_argument("--keep", type=float, default=0.65)
    ap.add_argument("--out", default=str(ROOT / "experiments" / "p0_openset_router_results.json"))
    a = ap.parse_args()

    caps = load_capabilities()
    train_caps, hold_caps = split_caps(caps, a.holdout_ratio, a.seed)
    train_ex = examples_for(train_caps, TRAIN_TEMPLATES)

    t0 = time.time()
    closed, info = train_router(train_ex, epochs=a.epochs, seed=a.seed, verbose=False)
    # 关键点：开放集路由的索引建在**全量注册表**上（含 33 项未训练能力），这正是"新增能力免重训"
    openr = OpenSetRouter(caps)
    hybrid = HybridRouter(closed, openr)

    L1 = examples_for(train_caps, TRAIN_TEMPLATES)
    L2 = examples_for(train_caps, EVAL_TEMPLATES)
    L3 = examples_for(hold_caps, EVAL_TEMPLATES)
    L1h = hard_examples(train_caps, TRAIN_TEMPLATES, a.keep)
    L2h = hard_examples(train_caps, EVAL_TEMPLATES, a.keep)
    L3h = hard_examples(hold_caps, EVAL_TEMPLATES, a.keep)

    def run(name, rows):
        c, _ = acc(rows, lambda s: closed.predict_topk(s, 1)[0]["capability"])
        o, _ = acc(rows, lambda s: openr.route(s)["capability"])
        h, _ = acc(rows, lambda s: hybrid.route(s)["capability"])
        return {"n": len(rows), "closed_top1": c, "openset_top1": o, "hybrid_top1": h}

    doc = {
        "ok": True,
        "kind": "p0_openset_router",
        "generated_at": time.strftime("%F %T"),
        "setup": {"capabilities": len(caps), "train_caps": len(train_caps), "holdout_caps": len(hold_caps),
                  "seed": a.seed, "epochs": a.epochs, "keep_ratio_for_hard": a.keep,
                  "elapsed_sec": round(time.time() - t0, 1), "closed_train_info": info},
        "easy_desc_verbatim": {
            "L1_seen_cap_seen_tpl": run("L1", L1),
            "L2_seen_cap_unseen_tpl": run("L2", L2),
            "L3_unseen_cap_unseen_tpl": run("L3", L3),
        },
        "hard_desc_degraded": {
            "L1_seen_cap_seen_tpl": run("L1h", L1h),
            "L2_seen_cap_unseen_tpl": run("L2h", L2h),
            "L3_unseen_cap_unseen_tpl": run("L3h", L3h),
        },
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(doc, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()