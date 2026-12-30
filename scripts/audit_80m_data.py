# -*- coding: utf-8 -*-
"""10M/80M 训练数据泄露审计与统计（基于 data.npz 实测）。"""
import json, hashlib, argparse
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "supermodel_10m" / "kaggle_dataset" / "data.npz"

def audit():
    z = np.load(DATA, allow_pickle=False)
    ids, lens, split = z["ids"], z["lens"].astype(int), z["split"].astype(int)
    seqs = [ids[i][:lens[i]].tobytes() for i in range(len(lens))]
    hashes = [hashlib.sha256(s).hexdigest() for s in seqs]
    tr = [h for h, s in zip(hashes, split) if s == 0]
    va = [h for h, s in zip(hashes, split) if s == 1]
    dup_train = len(tr) - len(set(tr))
    dup_val = len(va) - len(set(va))
    leak = len(set(tr) & set(va))
    lens_tr = lens[split == 0]; lens_va = lens[split == 1]
    return {
        "source": str(DATA), "total_pairs": int(len(lens)),
        "train_pairs": int((split == 0).sum()), "val_pairs": int((split == 1).sum()),
        "vocab_size": int(z["vocab_size"]), "max_seq": int(z["max_seq"]),
        "total_tokens": int(lens.sum()), "avg_len": round(float(lens.mean()), 2),
        "train_avg_len": round(float(lens_tr.mean()), 2), "val_avg_len": round(float(lens_va.mean()), 2),
        "max_len": int(lens.max()), "duplicate_train_exact": int(dup_train),
        "duplicate_val_exact": int(dup_val), "exact_train_val_leak": int(leak),
        "leak_rate_val": round(leak / max(1, len(va)), 4),
        "note": "仅对 data.npz 的 token 级序列做精确去重；10 条通用探针未在本文件单独标注，需训练脚本冻结探针清单另行校验。",
    }

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--json", action="store_true"); a = ap.parse_args()
    r = audit()
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        for k, v in r.items(): print(f"{k}: {v}")
