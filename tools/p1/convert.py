# -*- coding: utf-8 -*-
"""P1 检查点 ↔ npz 互转（供离线分发/本机 NumPy 侧加载同族权重；布局为 P1 kit 自有）。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from model import P1Model


def ckpt_to_npz(ckpt_path, out_path):
    st = torch.load(ckpt_path, map_location="cpu")
    arrays = {k: v.numpy() for k, v in st["model"].items()}
    np.savez(out_path, **arrays)
    meta = {"config": st.get("config"), "step": st.get("step"),
            "val_loss": st.get("val_loss"), "gate_loss": st.get("gate_loss")}
    Path(out_path).with_suffix(".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def npz_to_ckpt(npz_path, out_path):
    z = np.load(npz_path)
    sd = {k: torch.from_numpy(z[k]) for k in z.files}
    meta_p = Path(npz_path).with_suffix(".meta.json")
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.is_file() else {}
    model = P1Model(meta.get("config"))
    model.load_state_dict(sd)
    torch.save({"model": sd, "config": meta.get("config"), "step": meta.get("step"),
                "val_loss": meta.get("val_loss"), "gate_loss": meta.get("gate_loss")}, out_path)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["to_npz", "to_ckpt"])
    ap.add_argument("src")
    ap.add_argument("dst")
    a = ap.parse_args()
    if a.mode == "to_npz":
        print(json.dumps(ckpt_to_npz(a.src, a.dst), ensure_ascii=False))
    else:
        print(json.dumps(npz_to_ckpt(a.src, a.dst), ensure_ascii=False))


if __name__ == "__main__":
    main()