# -*- coding: utf-8 -*-
"""80M 生长审计：核对 10M→80M 候选的结构谱系与近函数保持差距。

用法：
  python scripts/80m_growth_audit.py --out data/supermodel_80m/growth_audit.json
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
from amika_ng.selfmodel.model import SelfLM  # noqa: E402


def _nll_and_preds(model: SelfLM, ids: np.ndarray, tg: np.ndarray, lens: np.ndarray,
                   indices: np.ndarray, max_tokens: int) -> tuple[float, int, np.ndarray]:
    total = 0.0
    ntok = 0
    preds = []
    for i in indices:
        L = min(int(lens[i]), int(max_tokens))
        if L < 2:
            continue
        x = ids[i:i + 1, :L].astype(np.int64)
        y = tg[i, :L].astype(np.int64)
        logits = model.forward(x)[0]
        mask = y != -100
        if not mask.any():
            continue
        lg = logits[mask]
        yy = y[mask]
        mx = lg.max(axis=-1, keepdims=True)
        lse = mx[..., 0] + np.log(np.exp(lg - mx).sum(axis=-1))
        total += float((lse - lg[np.arange(len(yy)), yy]).sum())
        ntok += int(len(yy))
        preds.append(lg.argmax(axis=-1))
    return total / max(1, ntok), ntok, np.concatenate(preds) if preds else np.array([], dtype=np.int64)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-model", default=str(ROOT / "data/supermodel/model.npz"))
    ap.add_argument("--to-model", default=str(ROOT / "data/supermodel_80m/candidate_init/model.npz"))
    ap.add_argument("--data", default=str(ROOT / "data/supermodel_10m/kaggle_dataset/data.npz"))
    ap.add_argument("--report", default=str(ROOT / "data/supermodel_80m/growth_map_10m_to_80m.json"))
    ap.add_argument("--out", default=str(ROOT / "data/supermodel_80m/growth_audit.json"))
    ap.add_argument("--max-seqs", type=int, default=16)
    ap.add_argument("--max-tokens", type=int, default=320)
    ap.add_argument("--max-nll-gap", type=float, default=0.01)
    ap.add_argument("--min-top1-agree", type=float, default=0.98)
    args = ap.parse_args()

    t0 = time.time()
    old = SelfLM.load(Path(args.from_model))
    new = SelfLM.load(Path(args.to_model))
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    d = np.load(args.data, allow_pickle=False)
    ids, tg, lens, split = d["ids"], d["tg"], d["lens"], d["split"]
    vi = np.where(split == 1)[0]
    order = vi[np.argsort(lens[vi])]
    if len(order) > args.max_seqs:
        pick = np.linspace(0, len(order) - 1, args.max_seqs).round().astype(int)
        indices = order[pick]
    else:
        indices = order

    old_nll, ntok, p_old = _nll_and_preds(old, ids, tg, lens, indices, args.max_tokens)
    new_nll, _, p_new = _nll_and_preds(new, ids, tg, lens, indices, args.max_tokens)
    nll_gap = float(new_nll - old_nll)
    top1_agree = float((p_old == p_new).mean()) if len(p_old) else 0.0

    od, nd = int(old.cfg["d_model"]), int(new.cfg["d_model"])
    inserted = [int(x) for x in report.get("inserted_layers", [])]
    inserted_active_ok = all(
        np.count_nonzero(new.params[f"l{i}.wo"]) > 0
        and np.count_nonzero(new.params[f"l{i}.w2"]) > 0
        for i in inserted
    )
    new_capacity_active_ok = bool(
        np.count_nonzero(new.params["wte"][:, od:]) > 0
        and np.count_nonzero(new.params["l0.wq"][:, -1]) > 0
        and np.count_nonzero(new.params["l0.w1"][od:, :]) > 0
        and np.count_nonzero(new.params["l0.w2"][:, od:]) > 0
    )
    total_elems = int(sum(v.size for v in new.params.values()))
    nonzero_elems = int(sum(np.count_nonzero(v) for v in new.params.values()))
    nonzero_fraction = nonzero_elems / max(1, total_elems)
    dense_ok = nonzero_fraction >= 0.98
    expected_rope = report.get("to", {}).get("rope_base")
    rope_ok = expected_rope is not None and abs(float(new.cfg["rope_base"]) - float(expected_rope)) < 1e-6
    lineage_ok = bool(inserted_active_ok and new_capacity_active_ok and dense_ok and rope_ok)
    calibration_pass = bool(nll_gap <= args.max_nll_gap and top1_agree >= args.min_top1_agree)

    result = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "old_model": str(Path(args.from_model)),
        "new_model": str(Path(args.to_model)),
        "data": str(Path(args.data)),
        "params": {"old": old.n_params, "new": new.n_params},
        "config": {
            "old": {k: old.cfg.get(k) for k in ("d_model", "n_layers", "n_heads", "n_kv_heads", "d_ff", "max_seq", "rope_base")},
            "new": {k: new.cfg.get(k) for k in ("d_model", "n_layers", "n_heads", "n_kv_heads", "d_ff", "max_seq", "rope_base")},
        },
        "lineage": {
            "layer_map": report.get("layer_map"),
            "inserted_layers": inserted,
            "inserted_active_ok": bool(inserted_active_ok),
            "new_dims_active_ok": new_capacity_active_ok,
            "dense_ok": bool(dense_ok),
            "nonzero_fraction": round(nonzero_fraction, 6),
            "rope_base_ok": bool(rope_ok),
            "compensation": report.get("compensation"),
            "lineage_ok": lineage_ok,
        },
        "calibration": {
            "split": "val",
            "seqs": int(len(indices)),
            "tokens": int(ntok),
            "max_tokens": int(args.max_tokens),
            "old_nll": float(old_nll),
            "new_nll": float(new_nll),
            "nll_gap": nll_gap,
            "top1_agreement": top1_agree,
            "thresholds": {"max_nll_gap": args.max_nll_gap, "min_top1_agreement": args.min_top1_agree},
            "pass": calibration_pass,
        },
        "new_meta": {
            "candidate": bool(new.meta.get("candidate", False)),
            "trained": bool(new.meta.get("trained", False)),
        },
        "verdict": "pass" if (lineage_ok and calibration_pass) else "fail",
        "note": "这是生长初始化功能保持审计，不代表 80M 已训练或可上线；候选仍为 trained=false。",
        "elapsed_s": round(time.time() - t0, 2),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"verdict": result["verdict"], "nll_gap": nll_gap, "top1_agreement": top1_agree,
                      "lineage_ok": lineage_ok, "tokens": ntok, "out": str(out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()