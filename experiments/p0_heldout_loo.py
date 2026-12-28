# -*- coding: utf-8 -*-
"""P0：留能力法（leave-capabilities-out）建独立泛化基线。

为什么必须做这一件事
--------------------
2026-12-25 的体检把三条线的问题摊开了：capability_tiny 在 495 道题上 92.12%，
但换一份数据（cap_v2）立刻掉到 21.21%。原因很直接——评测集与训练集同源，
92% 证明的是"背下来了"，不是"会了"。

现在这个脚本把评测做成三层，把三种能力分开计量：

  ① seen_cap  × seen_tpl   见过的能力 + 见过的问法   → 记忆（不该低于 90%）
  ② seen_cap  × unseen_tpl 见过的能力 + 换一种问法   → 模板泛化（目标 ≥70%）
  ③ unseen_cap× unseen_tpl 训练时完全没出现的能力    → 真泛化（目标 ≥30%）

第 ③ 层才是能不能对外说数字的地方。33 项能力在训练阶段被整体抽走，模型只学到
"其它能力长什么样"，然后要它认一项从没见过的能力——这才是开放世界里真实发生的事。

用法：
  python experiments/p0_heldout_loo.py [--holdout-ratio 0.2] [--seed 42]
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


def _split(caps, ratio: float, seed: int):
    idx = list(range(len(caps)))
    random.Random(seed).shuffle(idx)
    n_hold = max(1, int(round(len(caps) * ratio)))
    hold = {idx[i] for i in range(n_hold)}
    train_caps = [c for i, c in enumerate(caps) if i not in hold]
    hold_caps = [c for i, c in enumerate(caps) if i in hold]
    return train_caps, hold_caps


def _brief(res: dict) -> dict:
    return {k: res.get(k) for k in ("n", "top1", "top3", "by_category")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout-ratio", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--epochs", type=int, default=240)
    ap.add_argument("--out", default=str(ROOT / "experiments" / "p0_heldout_loo_results.json"))
    a = ap.parse_args()

    caps = load_capabilities()
    train_caps, hold_caps = _split(caps, a.holdout_ratio, a.seed)
    train_ex = examples_for(train_caps, TRAIN_TEMPLATES)
    seen_train = examples_for(train_caps, TRAIN_TEMPLATES)
    seen_eval = examples_for(train_caps, EVAL_TEMPLATES)
    unseen_eval = examples_for(hold_caps, EVAL_TEMPLATES)

    t0 = time.time()
    router, info = train_router(train_ex, epochs=a.epochs, seed=a.seed, verbose=False)
    r1 = evaluate_router(router, seen_train)
    r2 = evaluate_router(router, seen_eval)
    r3 = evaluate_router(router, unseen_eval)

    # ③ 层的"猜"基线：模型若完全不认识这些能力，随机从 165 项里挑一个的期望准确率
    # 上限是 1/165 ≈ 0.6%；但它也总是可能撞上同分类的能力名，所以同时给出
    # "预测落进正确分类"的比例，用来区分"糊对了类别但名字错"和"完全无关"。
    cat_hit = 0
    for d in (r3.get("details") or []):
        if d.get("pred_category") and d.get("category") and d["pred_category"] == d["category"]:
            cat_hit += 1
    cat_rate = round(cat_hit / max(1, len(r3.get("details") or [])), 4)

    doc = {
        "ok": True,
        "kind": "p0_leave_capabilities_out",
        "generated_at": time.strftime("%F %T"),
        "setup": {
            "capabilities_total": len(caps),
            "holdout_ratio": a.holdout_ratio,
            "seed": a.seed,
            "train_capabilities": len(train_caps),
            "holdout_capabilities": len(hold_caps),
            "holdout_names": [c["name"] for c in hold_caps],
            "train_examples": len(train_ex),
            "train_templates": len(TRAIN_TEMPLATES),
            "eval_templates": len(EVAL_TEMPLATES),
            "epochs": a.epochs,
            "elapsed_sec": round(time.time() - t0, 1),
            "train_info": info,
        },
        "layer1_seen_cap_seen_tpl": _brief(r1),
        "layer2_seen_cap_unseen_tpl": _brief(r2),
        "layer3_unseen_cap_unseen_tpl": _brief(r3),
        "layer3_category_hit_rate": cat_rate,
        "verdict": {},
    }
    v = doc["verdict"]
    v["memory_ok"] = (r1["top1"] or 0) >= 0.90
    v["template_generalization_ok"] = (r2["top1"] or 0) >= 0.70
    v["true_generalization_ok"] = (r3["top1"] or 0) >= 0.30
    v["reportable_top1"] = round(r3["top1"] or 0.0, 4)
    v["note"] = ("对外口径只认 layer3：训练时完全没出现的能力，换问法后还能认出来多少。"
                 "layer1 高只说明背下来了；layer2 高只说明模板族泛化。")

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "L1_seen_cap_seen_tpl": r1["top1"],
        "L2_seen_cap_unseen_tpl": r2["top1"],
        "L3_unseen_cap_unseen_tpl": r3["top1"],
        "L3_category_hit": cat_rate,
        "holdout": len(hold_caps),
        "verdict": v,
        "out": str(out),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()