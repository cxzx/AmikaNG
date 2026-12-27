"""165 项能力 → 路由分类器实测（训练集/评测集分开，报 top1/top3）。

只回答一个问题：这 165 项能力到底"进没进权重"，以及进了哪个权重。
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.capability_router import (  # noqa: E402
    EVAL_TEMPLATES,
    TRAIN_TEMPLATES,
    evaluate_router,
    examples_for,
    load_capabilities,
    train_router,
)


def main() -> int:
    caps = load_capabilities()
    print("能力清单项数", len(caps))
    train = examples_for(caps, TRAIN_TEMPLATES)
    evalset = examples_for(caps, EVAL_TEMPLATES)
    print("训练样本", len(train), "评测样本", len(evalset))
    t0 = time.time()
    router, info = train_router(train, epochs=220, seed=20261227)
    dt = time.time() - t0
    tr = evaluate_router(router, train)
    ev = evaluate_router(router, evalset)
    report = {
        "capabilities": len(caps),
        "train_examples": len(train),
        "eval_examples": len(evalset),
        "train_top1": tr.get("top1"),
        "train_top3": tr.get("top3"),
        "eval_top1": ev.get("top1"),
        "eval_top3": ev.get("top3"),
        "final_loss": info.get("loss"),
        "router_params": int(router.W1.size + router.b1.size + router.W2.size + router.b2.size),
        "seconds": round(dt, 1),
    }
    out = ROOT / "eval" / "reports" / "capability_router_eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())