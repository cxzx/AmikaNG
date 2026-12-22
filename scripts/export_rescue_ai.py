#!/usr/bin/env python3
"""Export Amika self-developed tiny LM weights + tokenizer into flat binaries
for the Python-free static C rescue runtime (Linux rescue initramfs)."""
from __future__ import annotations
import hashlib
import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "amika_ng" / "selfmodel" / "builtin" / "model.npz"
TOKENIZER = ROOT / "amika_ng" / "selfmodel" / "builtin" / "tokenizer.json"
ASSETS = ROOT / "amika_ng" / "assets"


def main() -> None:
    import numpy as np
    z = np.load(str(MODEL), allow_pickle=False)
    meta = json.loads(str(z["__meta__"].item()))
    cfg = {
        "vocab_size": int(meta["vocab_size"]), "d_model": int(meta["d_model"]),
        "n_layers": int(meta["n_layers"]), "n_heads": int(meta["n_heads"]),
        "d_ff": int(meta["d_ff"]), "max_seq": int(meta["max_seq"]),
        "rope_base": float(meta.get("rope_base", 10000.0)), "eps": float(meta.get("eps", 1e-5)),
    }
    # model binary
    out = bytearray()
    out += b"AMKLM01\x00"
    out += struct.pack("<6i2f", cfg["vocab_size"], cfg["d_model"], cfg["n_layers"], cfg["n_heads"],
                       cfg["d_ff"], cfg["max_seq"], cfg["rope_base"], cfg["eps"])
    order = ["wte"]
    for i in range(cfg["n_layers"]):
        pref = f"l{i}."
        order += [pref + "ln1", pref + "wq", pref + "wk", pref + "wv", pref + "wo",
                  pref + "ln2", pref + "w1", pref + "w2"]
    order.append("ln_f")
    for name in order:
        arr = np.ascontiguousarray(z[name], dtype="<f4")
        out += arr.tobytes()
    model_bin = ASSETS / "amika_lm.bin"
    model_bin.write_bytes(bytes(out))

    # tokenizer binary: header + uint16 merge pairs
    tok = json.loads(TOKENIZER.read_text(encoding="utf-8"))
    merges = tok.get("merges") or []
    tout = bytearray()
    tout += b"AMKTOK1\x00"
    tout += struct.pack("<I", len(merges))
    for a, b in merges:
        tout += struct.pack("<HH", int(a), int(b))
    tok_bin = ASSETS / "amika_tok.bin"
    tok_bin.write_bytes(bytes(tout))

    manifest = {
        "model": "amika_lm.bin", "tokenizer": "amika_tok.bin",
        "config": cfg, "merges": len(merges),
        "model_bytes": len(out), "tokenizer_bytes": len(tout),
        "model_sha256": hashlib.sha256(out).hexdigest(),
        "tokenizer_sha256": hashlib.sha256(tout).hexdigest(),
        "format": "AMKLM01/AMKTOK1 little-endian float32/uint16",
    }
    (ASSETS / "rescue_ai_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()