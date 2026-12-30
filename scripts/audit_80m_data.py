# -*- coding: utf-8 -*-
"""10M/80M 训练数据泄露审计、长度分桶与数据规模充足度检查（基于 data.npz 实测）。"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "supermodel_10m" / "kaggle_dataset" / "data.npz"
PARAMS_80M = 78_536_448


def _ngrams(seq: np.ndarray, n: int = 5):
    return {tuple(int(v) for v in seq[i:i + n]) for i in range(max(0, len(seq) - n + 1))}


def audit(data_path: Path = DATA) -> dict:
    z = np.load(data_path, allow_pickle=False)
    ids, lens, split = z["ids"], z["lens"].astype(int), z["split"].astype(int)
    seqs = [ids[i][:lens[i]].tobytes() for i in range(len(lens))]
    hashes = [hashlib.sha256(s).hexdigest() for s in seqs]
    tr = [h for h, s in zip(hashes, split) if s == 0]
    va = [h for h, s in zip(hashes, split) if s == 1]
    dup_train = len(tr) - len(set(tr))
    dup_val = len(va) - len(set(va))
    leak = len(set(tr) & set(va))
    lens_tr = lens[split == 0]
    lens_va = lens[split == 1]

    # 5-gram 近似重复：训练集全局 5-gram 集合，与每条验证序列比较覆盖率
    train_grams = set()
    for i in np.where(split == 0)[0]:
        train_grams.update(_ngrams(ids[i][:lens[i]], 5))
    overlaps = []
    for i in np.where(split == 1)[0]:
        grams = _ngrams(ids[i][:lens[i]], 5)
        if grams:
            overlaps.append(len(grams & train_grams) / len(grams))
    overlaps_arr = np.asarray(overlaps, dtype=np.float64) if overlaps else np.zeros(1)
    near_dup = int((overlaps_arr >= 0.8).sum())

    total_tokens = int(lens.sum())
    buckets = {
        "le_64": int((lens <= 64).sum()),
        "65_160": int(((lens > 64) & (lens <= 160)).sum()),
        "161_320": int(((lens > 160) & (lens <= 320)).sum()),
        "gt_320": int((lens > 320).sum()),
    }
    max_seq = int(z["max_seq"])
    tokens_per_param = total_tokens / float(PARAMS_80M)
    end_id_in_data = int(z["end_id"]) if "end_id" in z.files else None
    tok_path = data_path.parent / "tokenizer.json"
    end_id_expected = None
    if tok_path.exists():
        try:
            tok_meta = json.loads(tok_path.read_text(encoding="utf-8"))
            specials = list(tok_meta.get("specials") or [])
            if "<|end|>" in specials:
                end_id_expected = specials.index("<|end|>")
        except Exception:
            end_id_expected = None
    end_id_ok = bool(end_id_in_data is not None and end_id_expected is not None
                     and end_id_in_data == end_id_expected)
    return {
        "source": str(data_path),
        "total_pairs": int(len(lens)),
        "train_pairs": int((split == 0).sum()),
        "val_pairs": int((split == 1).sum()),
        "vocab_size": int(z["vocab_size"]),
        "max_seq": max_seq,
        "end_id_in_data": end_id_in_data,
        "end_id_expected": end_id_expected,
        "end_id_ok": end_id_ok,
        "total_tokens": total_tokens,
        "avg_len": round(float(lens.mean()), 2),
        "train_avg_len": round(float(lens_tr.mean()), 2),
        "val_avg_len": round(float(lens_va.mean()), 2),
        "max_len": int(lens.max()),
        "length_buckets": buckets,
        "duplicate_train_exact": int(dup_train),
        "duplicate_val_exact": int(dup_val),
        "exact_train_val_leak": int(leak),
        "leak_rate_val": round(leak / max(1, len(va)), 4),
        "val_near_dup_5gram_threshold": 0.8,
        "val_near_dup_5gram_count": near_dup,
        "val_near_dup_5gram_rate": round(near_dup / max(1, len(overlaps)), 4),
        "val_5gram_overlap_mean": round(float(overlaps_arr.mean()), 4),
        "val_5gram_overlap_p95": round(float(np.percentile(overlaps_arr, 95)), 4),
        "seq_le_max_seq_rate": round(float((lens <= max_seq).mean()), 4),
        "seq_le_512_rate": round(float((lens <= 512).mean()), 4),
        "seq_le_1024_rate": round(float((lens <= 1024).mean()), 4),
        "params_80m": PARAMS_80M,
        "tokens_per_param_80m": round(tokens_per_param, 6),
        "tokens_for_1x_params": PARAMS_80M,
        "tokens_for_20x_params": PARAMS_80M * 20,
        "data_adequate_1x": bool(total_tokens >= PARAMS_80M),
        "data_adequate_20x": bool(total_tokens >= PARAMS_80M * 20),
        "note": "仅对 data.npz 做精确去重与 5-gram 近似重复审计；10 条通用探针未单独标注，需训练脚本冻结探针清单另行校验。当前数据量远低于 80M 上线所需规模时，只能用于冒烟/过拟合排错，不能作为通用能力验收依据。",
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    r = audit(Path(a.data))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        for k, v in r.items():
            print(f"{k}: {v}")