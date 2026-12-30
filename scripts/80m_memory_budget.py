# -*- coding: utf-8 -*-
"""青龙 80M 档显存预算（公式推算，非 T4 实测）。"""
import json, argparse
P = 78_536_448
CFG = {"d_model": 768, "n_layers": 12, "n_heads": 12, "n_kv_heads": 6, "d_ff": 2048, "max_seq": 1024}

def budget(batch=1, seq=1024, grad_ckpt=True, weight_bytes=4, train=True):
    w = P * weight_bytes
    g = P * 4 if train else 0
    opt = P * 8 if train else 0  # Adam m/v fp32
    master = P * 4 if train else 0
    act = batch * seq * CFG["d_model"] * CFG["n_layers"] * 4 * (2 if grad_ckpt else 12) if train else 0
    runtime = 2 * 1024 ** 3 if train else 512 * 1024 ** 2
    total = w + g + opt + master + act + runtime
    return {"batch": batch, "seq": seq, "weights_gb": round(w/2**30, 3), "grads_gb": round(g/2**30, 3),
            "optimizer_gb": round((opt+master)/2**30, 3), "activation_gb": round(act/2**30, 3),
            "runtime_overhead_gb": round(runtime/2**30, 3), "total_gb": round(total/2**30, 2),
            "fits_16gb": total <= 16 * 2**30}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--json", action="store_true"); a = ap.parse_args()
    rows = {"infer_fp32": budget(train=False, weight_bytes=4),
            "infer_fp16": budget(train=False, weight_bytes=2),
            "train_fp32_b1_s1024": budget(1, 1024),
            "train_fp32_b2_s1024": budget(2, 1024),
            "train_fp32_b4_s1024": budget(4, 1024),
            "train_fp32_b1_s1024_no_ckpt": budget(1, 1024, grad_ckpt=False)}
    print(json.dumps(rows, ensure_ascii=False, indent=2) if a.json else "\n".join(
        f"{k}: total={v['total_gb']}GB fits16={v['fits_16gb']}" for k, v in rows.items()))
