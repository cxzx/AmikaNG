# -*- coding: utf-8 -*-
"""10M v3 → 80M 档候选权重映射（纯 NumPy，不覆盖线上权重）。

旧 6 层按中间插入复制成 12 层：重复层 wo/w2 置零，使其初始为恒等残差；
宽度 384→768 时 head_dim 48→64 按头补零，旧 6 层在新增维度为 0 时输出与 10M 等价。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

import numpy as np

NEW_80M_CFG = {
    "vocab_size": 860, "d_model": 768, "n_layers": 12, "n_heads": 12,
    "d_ff": 2048, "max_seq": 1024, "rope_base": 10000.0, "eps": 1e-5,
}


def _pad_rows_heads(w: np.ndarray, old_h: int, new_h: int, old_dh: int, new_dh: int,
                    old_cols: int, new_cols: int) -> np.ndarray:
    out = np.zeros((new_h * new_dh, new_cols), dtype=np.float32)
    for h in range(min(old_h, new_h)):
        out[h * new_dh:h * new_dh + old_dh, :min(old_cols, new_cols)] = \
            w[h * old_dh:(h + 1) * old_dh, :min(old_cols, new_cols)]
    return out


def _pad_cols_heads(w: np.ndarray, old_h: int, new_h: int, old_dh: int, new_dh: int,
                    old_rows: int, new_rows: int) -> np.ndarray:
    out = np.zeros((new_rows, new_h * new_dh), dtype=np.float32)
    for h in range(min(old_h, new_h)):
        out[:min(old_rows, new_rows), h * new_dh:h * new_dh + old_dh] = \
            w[:min(old_rows, new_rows), h * old_dh:(h + 1) * old_dh]
    return out


def _pad_2d(w: np.ndarray, new_r: int, new_c: int) -> np.ndarray:
    out = np.zeros((new_r, new_c), dtype=np.float32)
    r, c = min(w.shape[0], new_r), min(w.shape[1], new_c)
    out[:r, :c] = w[:r, :c]
    return out


def _pad_norm(v: np.ndarray, new_d: int) -> np.ndarray:
    out = np.ones(new_d, dtype=np.float32)
    out[:min(len(v), new_d)] = v[:min(len(v), new_d)]
    return out


def growth_10m_to_80m_params(old_params: Dict[str, np.ndarray], old_cfg: dict,
                             new_cfg: dict | None = None) -> tuple[Dict[str, np.ndarray], dict]:
    """返回 (80M候选参数, 映射报告)。报告记录每层来源与零初始化层，不冒充已训练模型。"""
    new_cfg = dict(NEW_80M_CFG if new_cfg is None else new_cfg)
    od, nd = int(old_cfg["d_model"]), int(new_cfg["d_model"])
    oh, nh = int(old_cfg["n_heads"]), int(new_cfg["n_heads"])
    okv = int(old_cfg.get("n_kv_heads") or max(1, oh // 2))
    nkv = int(new_cfg.get("n_kv_heads") or max(1, nh // 2))
    old_dh, new_dh = od // oh, nd // nh
    off, nff = int(old_cfg["d_ff"]), int(new_cfg["d_ff"])
    ol, nl = int(old_cfg["n_layers"]), int(new_cfg["n_layers"])
    if nl < ol or nd < od or nh < oh or nkv < okv:
        raise ValueError("只支持向更大配置生长")
    layer_map = list(range(ol)) + [i % ol for i in range(nl - ol)]
    # 中间插入：把新增层集中到旧模型中部，首尾旧层保持原位
    k = ol // 2
    layer_map = list(range(k + 1)) + [k] * (nl - ol) + list(range(k + 1, ol))
    out: Dict[str, np.ndarray] = {}
    out["wte"] = _pad_2d(np.asarray(old_params["wte"], dtype=np.float32), new_cfg["vocab_size"], nd)
    seen = set()
    inserted = []
    for i, src in enumerate(layer_map):
        p = f"l{src}."
        out[f"l{i}.ln1"] = _pad_norm(np.asarray(old_params[p + "ln1"]), nd)
        out[f"l{i}.wq"] = _pad_cols_heads(np.asarray(old_params[p + "wq"], dtype=np.float32),
                                          oh, nh, old_dh, new_dh, od, nd)
        out[f"l{i}.wk"] = _pad_cols_heads(np.asarray(old_params[p + "wk"], dtype=np.float32),
                                          okv, nkv, old_dh, new_dh, od, nd)
        out[f"l{i}.wv"] = _pad_cols_heads(np.asarray(old_params[p + "wv"], dtype=np.float32),
                                          okv, nkv, old_dh, new_dh, od, nd)
        out[f"l{i}.wo"] = _pad_rows_heads(np.asarray(old_params[p + "wo"], dtype=np.float32),
                                          oh, nh, old_dh, new_dh, od, nd)
        out[f"l{i}.ln2"] = _pad_norm(np.asarray(old_params[p + "ln2"]), nd)
        out[f"l{i}.w1"] = _pad_2d(np.asarray(old_params[p + "w1"], dtype=np.float32), nd, nff)
        out[f"l{i}.wg"] = _pad_2d(np.asarray(old_params[p + "wg"], dtype=np.float32), nd, nff)
        out[f"l{i}.w2"] = _pad_2d(np.asarray(old_params[p + "w2"], dtype=np.float32), nff, nd)
        if src in seen:
            # 插入层：输出投影置零，初始不改变残差流
            out[f"l{i}.wo"] = np.zeros_like(out[f"l{i}.wo"])
            out[f"l{i}.w2"] = np.zeros_like(out[f"l{i}.w2"])
            inserted.append(i)
        else:
            seen.add(src)
    out["ln_f"] = _pad_norm(np.asarray(old_params["ln_f"]), nd)
    # 自检：参数量按 SelfLM 口径计算（含共享 wte，不含重复计数）
    params_n = int(sum(v.size for v in out.values()))
    report = {
        "from": {"d_model": od, "n_layers": ol, "n_heads": oh, "n_kv_heads": okv,
                 "d_ff": off, "max_seq": int(old_cfg["max_seq"]), "head_dim": old_dh},
        "to": {"d_model": nd, "n_layers": nl, "n_heads": nh, "n_kv_heads": nkv,
               "d_ff": nff, "max_seq": int(new_cfg["max_seq"]), "head_dim": new_dh},
        "layer_map": layer_map,
        "inserted_layers_zero_output": inserted,
        "params": params_n,
        "strict_function_preserving_for_old_layers": False,
        "note": "head_dim 48→64 改变注意力缩放与 RoPE 频率，初始只做补零适配、非严格函数等价；候选未训练，不得覆盖线上 model.npz。",
    }
    return out, report


def save_growth_report(report: dict, path: str | Path) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)

