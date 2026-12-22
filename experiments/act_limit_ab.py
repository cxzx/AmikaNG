"""FFN 预激活限幅 A/B（clean-room 借鉴 gpt-oss SwiGLU clamp 思想，自研实现）。

同配方（eval_harness A 臂结构/语料/预算）下比较 act_limit=0（基线）与 7.0（限幅），
3 种子 × 200 步；按 (seed, sample) 配对 bootstrap CI；不改动官方 eval_harness 产物。
用法：python experiments/act_limit_ab.py [--seeds 3] [--steps 200]
产物：experiments/act_limit_ab_results.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))
from amika_ng.selfmodel import train as T  # noqa: E402
from eval_harness import EVAL_TEXTS, sample_eval, bootstrap_ci  # noqa: E402

MODEL = {"d_model": 64, "n_layers": 2, "n_heads": 4, "d_ff": 256, "max_seq": 64}


def run_arm(act_limit: float, seeds, steps: int) -> list:
    rows = []
    for sd in seeds:
        store = ROOT / "experiments" / "eval_runs" / f"ab_act{act_limit}_s{sd}"
        tr_cfg = dict(steps=steps, batch=4, lr=0.003, seed=sd,
                      merges=420, use_extended_corpus=True)
        cfg = {"selfmodel": {"arch": "selflm",
                             "model": dict(MODEL, act_limit=act_limit),
                             "train": tr_cfg}}
        t0 = time.time()
        s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=False)
        model, tok = T.load_model(store_dir=str(store))
        ev = sample_eval(model, tok, EVAL_TEXTS)
        rows.append({"seed": sd, "val_loss": s["val_loss"],
                     "eval_loss": float(np.mean([r["loss"] for r in ev])),
                     "top1": float(np.mean([r["top1"] for r in ev])),
                     "samples": ev, "wall_s": round(time.time() - t0, 1)})
        print(f"act_limit={act_limit} seed={sd} val={s['val_loss']:.4f} "
              f"eval={rows[-1]['eval_loss']:.4f}", flush=True)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--limit", type=float, default=7.0)
    ap.add_argument("--out", default="act_limit_ab_results.json")
    args = ap.parse_args()
    seeds = [20261222 + i for i in range(args.seeds)]
    base = run_arm(0.0, seeds, args.steps)
    clamped = run_arm(args.limit, seeds, args.steps)
    out = {"seeds": seeds, "steps": args.steps, "act_limit": args.limit,
           "idea": "gpt-oss SwiGLU clamp 思想 → 自研 GELU 预激活限幅（act_limit）",
           "source": "https://raw.githubusercontent.com/openai/gpt-oss/main/gpt_oss/torch/model.py（只读研读，未复制源码）",
           "arms": {"baseline": base, f"act_limit_{args.limit}": clamped}, "pairs": {}}
    for metric in ("val_loss", "eval_loss", "top1"):
        diffs = np.array([c[metric] - b[metric] for b, c in zip(base, clamped)])
        out["pairs"][metric] = bootstrap_ci(diffs)
    # 样例级配对（eval_loss）
    sd_diffs = []
    for b, c in zip(base, clamped):
        for rb, rc in zip(b["samples"], c["samples"]):
            sd_diffs.append(rc["loss"] - rb["loss"])
    out["pairs"]["sample_eval_loss"] = bootstrap_ci(np.array(sd_diffs))
    path = ROOT / "experiments" / args.out
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["pairs"], ensure_ascii=False, indent=1), flush=True)
    print("written", path, flush=True)


if __name__ == "__main__":
    main()