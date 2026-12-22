"""块级 FP4 专家权重量化（clean-room 自研，MXFP4 思想）诚实评测。

同模型同评测集比较：fp32 专家权重 vs 块级 FP4 量化后反量化的专家权重，
报告 eval_loss / top1 / 样例级配对差值。不改动官方 eval_harness 产物。
用法：python experiments/weight_quant_check.py [--seeds 2] [--steps 60]
产物：experiments/weight_quant_check_results.json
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

MODEL = dict(d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64,
             kv_latent_dim=16, rope_key_dim=8, n_routed_experts=8, n_shared_experts=1,
             top_k_experts=2, expert_seg=4, mtp_depth=1, mtp_lambda=0.1,
             index_topk=0, local_window=0, qk_norm=True,
             attn_sink=True, gate_mode="softmax_topk", balance_mode="quantile",
             kv_share_group=2, rope_partial=0.5)


def run_seed(sd: int, steps: int) -> dict:
    store = ROOT / "experiments" / "eval_runs" / f"wq_s{sd}"
    tr_cfg = dict(steps=steps, batch=4, lr=0.003, seed=sd, merges=420, use_extended_corpus=True)
    cfg = {"selfmodel": {"arch": "latent_moe", "model": dict(MODEL), "train": tr_cfg}}
    t0 = time.time()
    s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=False)
    model, tok = T.load_model(store_dir=str(store))
    fp = sample_eval(model, tok, EVAL_TEXTS)
    fp_loss = float(np.mean([r["loss"] for r in fp]))
    fp_top1 = float(np.mean([r["top1"] for r in fp]))
    stats = model.enable_weight_quant("fp4_block")
    summ = model.weight_quant_summary()
    q = sample_eval(model, tok, EVAL_TEXTS)
    q_loss = float(np.mean([r["loss"] for r in q]))
    q_top1 = float(np.mean([r["top1"] for r in q]))
    model.disable_weight_quant()
    # 反量化后再验一次 = 原全精度（确认 disable 生效）
    chk = sample_eval(model, tok, EVAL_TEXTS)
    chk_loss = float(np.mean([r["loss"] for r in chk]))
    out = {"seed": sd, "steps": steps, "val_loss": s["val_loss"],
           "fp32_eval_loss": round(fp_loss, 4), "fp32_top1": round(fp_top1, 4),
           "fp4_eval_loss": round(q_loss, 4), "fp4_top1": round(q_top1, 4),
           "delta_loss": round(q_loss - fp_loss, 4),
           "delta_top1": round(q_top1 - fp_top1, 4),
           "quant_summary": summ, "restored_loss": round(chk_loss, 4),
           "sample_loss_diffs": [round(rq["loss"] - rf["loss"], 5) for rf, rq in zip(fp, q)],
           "wall_s": round(time.time() - t0, 1)}
    print("seed", sd, "fp32", out["fp32_eval_loss"], "fp4", out["fp4_eval_loss"],
          "ratio", summ.get("ratio"), "worst_rel", summ.get("worst_rel_rms_err"), flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=2)
    ap.add_argument("--steps", type=int, default=60)
    args = ap.parse_args()
    seeds = [20261222 + i for i in range(args.seeds)]
    runs = [run_seed(sd, args.steps) for sd in seeds]
    diffs = np.array([d for r in runs for d in r["sample_loss_diffs"]])
    out = {"seeds": seeds, "steps": args.steps, "runs": runs,
           "idea": "OCP MXFP4 / gpt-oss 只量化 MoE 专家权重思想 → 自研块级 FP4 量化（weight_quant.py）",
           "source": "https://raw.githubusercontent.com/openai/gpt-oss/main/gpt_oss/torch/weights.py（只读研读，未复制源码）",
           "pairs": {"sample_loss_fp4_minus_fp32": bootstrap_ci(diffs)}}
    path = ROOT / "experiments" / "weight_quant_check_results.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["pairs"], ensure_ascii=False), flush=True)
    print("written", path, flush=True)


if __name__ == "__main__":
    main()