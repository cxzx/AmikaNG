# -*- coding: utf-8 -*-
"""训练能力路由模型：165 项能力全部进入模型权重（纯 NumPy 浅层分类器）。

用法：
  python experiments/train_capability_router.py --out-dir <dir> --result-out experiments/capability_router_results.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.capability_router import (
    TRAIN_TEMPLATES, EVAL_TEMPLATES, load_capabilities, examples_for,
    train_router, evaluate_router,
)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(ROOT / "data" / "capability_router"))
    ap.add_argument("--result-out", default=str(ROOT / "experiments" / "capability_router_results.json"))
    ap.add_argument("--dim", type=int, default=2048)
    ap.add_argument("--hidden", type=int, default=128)
    ap.add_argument("--epochs", type=int, default=240)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    caps = load_capabilities()
    train_ex = examples_for(caps, TRAIN_TEMPLATES)
    eval_ex = examples_for(caps, EVAL_TEMPLATES)
    t0 = time.time()
    router, info = train_router(train_ex, dim=a.dim, hidden=a.hidden, epochs=a.epochs,
                                lr=a.lr, seed=a.seed, verbose=True)
    train_eval = evaluate_router(router, train_ex)
    eval_eval = evaluate_router(router, eval_ex)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    model_path = out / "router.npz"
    router.save(model_path)
    meta = {
        "capabilities": len(caps),
        "categories": len({c["category"] for c in caps}),
        "feature_dim": a.dim,
        "hidden": a.hidden,
        "params": int(router.W1.size + router.b1.size + router.W2.size + router.b2.size),
        "train_examples": len(train_ex),
        "eval_examples": len(eval_ex),
        "epochs": a.epochs,
        "elapsed_sec": round(time.time() - t0, 2),
        "model_path": str(model_path),
        "note": "165 项能力全部在训练标签中；评测用未见 prompt 模板，不含能力本身泄漏。",
    }
    doc = {
        "ok": True,
        "train_info": info,
        "train": {k: train_eval[k] for k in ("n", "top1", "top3", "by_category")},
        "eval_unseen_templates": {k: eval_eval[k] for k in ("n", "top1", "top3", "by_category")},
        "eval_details": eval_eval.get("details", []),
        "meta": meta,
    }
    result_path = Path(a.result_out)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "router_meta.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "params": meta["params"], "train_top1": train_eval["top1"],
                      "eval_top1": eval_eval["top1"], "eval_top3": eval_eval["top3"],
                      "model": str(model_path), "result": str(result_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
