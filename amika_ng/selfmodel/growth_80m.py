# -*- coding: utf-8 -*-
"""10M v3 → 80M 档候选权重映射（纯 NumPy，不覆盖线上权重）。

旧 6 层按中间插入复制成 12 层；插入层与新扩展的宽度/头/MLP 单元都用**小幅非零随机值**
初始化，而不是置零：置零会让新增维度和新增隐藏单元在反向传播中梯度恒为零，形成
“78M 参数槽位、实际仍只有 10M 有效容量”的僵化子网。新增部分保持小尺度，使候选在
初始化时仍接近老模型功能，但所有新增参数都有非零梯度、可以被训练唤醒。

这是“近函数保持 + 可训练扩展”初始化，不宣称严格逐位等价；候选未训练，不得覆盖线上 model.npz。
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
DEFAULT_GROWTH_SEED = 20261230
# 新增宽度/头/隐藏单元的随机初始化尺度：远小于老权重，保证近函数保持的同时梯度非零
NEW_CAPACITY_STD = 0.0005
# 插入层的残差输出投影缩放：让插入层初始近似恒等，但 wo/w2 及其上游参数仍有非零梯度
INSERTED_OUTPUT_SCALE = 0.005


def _split_half_map(old_dh: int, new_dh: int):
    """RoPE 采用前半/后半配对：旧 head 前半保持，后半整体移到新 head 后半。"""
    half = old_dh // 2
    out = []
    for d in range(old_dh):
        if d < half:
            out.append(d)
        else:
            out.append(d - half + new_dh // 2)
    return out


def _fill_unmapped(out: np.ndarray, mask: np.ndarray, rng: np.random.Generator, std: float) -> None:
    """把未被旧权重覆盖的位置填成小幅非零随机值（原地修改）。"""
    noise = rng.normal(0.0, std, size=out.shape).astype(np.float32)
    out[~mask] = noise[~mask]


def _pad_embedding(w: np.ndarray, new_v: int, old_d: int, new_d: int,
                   rng: np.random.Generator, std: float) -> np.ndarray:
    out = np.zeros((new_v, new_d), dtype=np.float32)
    mask = np.zeros((new_v, new_d), dtype=bool)
    r, c = min(w.shape[0], new_v), min(w.shape[1], old_d)
    out[:r, :c] = w[:r, :c]
    mask[:r, :c] = True
    _fill_unmapped(out, mask, rng, std)
    return out


def _pad_norm(v: np.ndarray, old_d: int, new_d: int) -> np.ndarray:
    """宽度扩展时缩放旧维 RMSNorm 权重，抵消新增维带来的 sqrt(new_d/old_d) 放大。

    新增维度的 g 也设为同一缩放尺度（非零），保证新增维度可以被归一化、参与训练。
    """
    scale = (float(old_d) / float(new_d)) ** 0.5
    out = np.full(new_d, scale, dtype=np.float32)
    src = np.asarray(v, dtype=np.float32)
    out[:min(len(src), new_d)] = src[:min(len(src), new_d)] * scale
    return out


def _pad_rows_heads(w: np.ndarray, old_h: int, new_h: int, old_dh: int, new_dh: int,
                    old_cols: int, new_cols: int, rng: np.random.Generator,
                    std: float) -> np.ndarray:
    """wo 类：输入维按 head 映射，输出维从 old_cols 扩展到 new_cols；新位置非零随机。"""
    out = np.zeros((new_h * new_dh, new_cols), dtype=np.float32)
    mask = np.zeros_like(out, dtype=bool)
    col_map = _split_half_map(old_dh, new_dh)
    for h in range(min(old_h, new_h)):
        for d, nd in enumerate(col_map):
            old_row = h * old_dh + d
            new_row = h * new_dh + nd
            ncols = min(old_cols, new_cols)
            out[new_row, :ncols] = w[old_row, :ncols]
            mask[new_row, :ncols] = True
    _fill_unmapped(out, mask, rng, std)
    return out


def _pad_cols_heads(w: np.ndarray, old_h: int, new_h: int, old_dh: int, new_dh: int,
                    old_rows: int, new_rows: int, rng: np.random.Generator,
                    std: float) -> np.ndarray:
    """wq/wk/wv 类：输入维从 old_rows 扩展到 new_rows，输出 head 映射；新位置非零随机。"""
    out = np.zeros((new_rows, new_h * new_dh), dtype=np.float32)
    mask = np.zeros_like(out, dtype=bool)
    col_map = _split_half_map(old_dh, new_dh)
    for h in range(min(old_h, new_h)):
        for d, nd in enumerate(col_map):
            old_col = h * old_dh + d
            new_col = h * new_dh + nd
            nrows = min(old_rows, new_rows)
            out[:nrows, new_col] = w[:nrows, old_col]
            mask[:nrows, new_col] = True
    _fill_unmapped(out, mask, rng, std)
    return out


def _pad_2d(w: np.ndarray, new_r: int, new_c: int, rng: np.random.Generator,
            std: float) -> np.ndarray:
    """w1/wg/w2 类：保留旧左上块，新增行列用小随机值填充。"""
    out = np.zeros((new_r, new_c), dtype=np.float32)
    mask = np.zeros((new_r, new_c), dtype=bool)
    r, c = min(w.shape[0], new_r), min(w.shape[1], new_c)
    out[:r, :c] = w[:r, :c]
    mask[:r, :c] = True
    _fill_unmapped(out, mask, rng, std)
    return out


def growth_10m_to_80m_params(old_params: Dict[str, np.ndarray], old_cfg: dict,
                             new_cfg: dict | None = None, *,
                             seed: int = DEFAULT_GROWTH_SEED,
                             new_std: float = NEW_CAPACITY_STD,
                             inserted_output_scale: float = INSERTED_OUTPUT_SCALE,
                             ) -> tuple[Dict[str, np.ndarray], dict]:
    """返回 (80M候选参数, 映射报告)。

    报告记录每层来源、新容量初始化方式与随机种子；不冒充已训练模型。
    """
    new_cfg = dict(NEW_80M_CFG if new_cfg is None else new_cfg)
    od, nd = int(old_cfg["d_model"]), int(new_cfg["d_model"])
    oh, nh = int(old_cfg["n_heads"]), int(new_cfg["n_heads"])
    okv = int(old_cfg.get("n_kv_heads") or max(1, oh // 2))
    nkv = int(new_cfg.get("n_kv_heads") or max(1, nh // 2))
    old_dh, new_dh = od // oh, nd // nh
    off, nff = int(old_cfg["d_ff"]), int(new_cfg["d_ff"])
    ol, nl = int(old_cfg["n_layers"]), int(new_cfg["n_layers"])
    if nl < ol or nd < od or nh < oh or nkv < okv or nff < off:
        raise ValueError("只支持向更大配置生长")
    # RoPE 旧维频率保持不变需要 base_new^(1/new_dh)=base_old^(1/old_dh)
    old_rope = float(old_cfg.get("rope_base") or 10000.0)
    new_rope = old_rope ** (float(new_dh) / float(old_dh))
    new_cfg["rope_base"] = new_rope
    qk_scale = (float(new_dh) / float(old_dh)) ** 0.5
    rng = np.random.default_rng(int(seed))
    # 中间插入：把新增层集中到旧模型中部，首尾旧层保持原位
    k = ol // 2
    layer_map = list(range(k + 1)) + [k] * (nl - ol) + list(range(k + 1, ol))
    out: Dict[str, np.ndarray] = {}
    out["wte"] = _pad_embedding(np.asarray(old_params["wte"], dtype=np.float32),
                                new_cfg["vocab_size"], od, nd, rng, new_std)
    seen = set()
    inserted = []
    for i, src in enumerate(layer_map):
        p = f"l{src}."
        is_inserted = src in seen
        out[f"l{i}.ln1"] = _pad_norm(np.asarray(old_params[p + "ln1"]), od, nd)
        wq = _pad_cols_heads(np.asarray(old_params[p + "wq"], dtype=np.float32),
                             oh, nh, old_dh, new_dh, od, nd, rng, new_std)
        out[f"l{i}.wq"] = (wq * qk_scale).astype(np.float32)
        out[f"l{i}.wk"] = _pad_cols_heads(np.asarray(old_params[p + "wk"], dtype=np.float32),
                                         okv, nkv, old_dh, new_dh, od, nd, rng, new_std)
        out[f"l{i}.wv"] = _pad_cols_heads(np.asarray(old_params[p + "wv"], dtype=np.float32),
                                         okv, nkv, old_dh, new_dh, od, nd, rng, new_std)
        out[f"l{i}.wo"] = _pad_rows_heads(np.asarray(old_params[p + "wo"], dtype=np.float32),
                                         oh, nh, old_dh, new_dh, od, nd, rng, new_std)
        out[f"l{i}.ln2"] = _pad_norm(np.asarray(old_params[p + "ln2"]), od, nd)
        out[f"l{i}.w1"] = _pad_2d(np.asarray(old_params[p + "w1"], dtype=np.float32),
                                  nd, nff, rng, new_std)
        out[f"l{i}.wg"] = _pad_2d(np.asarray(old_params[p + "wg"], dtype=np.float32),
                                  nd, nff, rng, new_std)
        out[f"l{i}.w2"] = _pad_2d(np.asarray(old_params[p + "w2"], dtype=np.float32),
                                  nff, nd, rng, new_std)
        if is_inserted:
            # 插入层：旧输出块乘以小系数，近似恒等但非零；
            # 新增输出行列保持小随机尺度，不整体压到零。
            mask_wo = np.zeros_like(out[f"l{i}.wo"], dtype=bool)
            col_map = _split_half_map(old_dh, new_dh)
            for h in range(min(oh, nh)):
                for d, ndc in enumerate(col_map):
                    mask_wo[h * new_dh + ndc, :min(od, nd)] = True
            out[f"l{i}.wo"] = np.where(mask_wo, out[f"l{i}.wo"] * inserted_output_scale,
                                       out[f"l{i}.wo"]).astype(np.float32)
            mask_w2 = np.zeros_like(out[f"l{i}.w2"], dtype=bool)
            mask_w2[:min(off, nff), :min(od, nd)] = True
            out[f"l{i}.w2"] = np.where(mask_w2, out[f"l{i}.w2"] * inserted_output_scale,
                                       out[f"l{i}.w2"]).astype(np.float32)
            inserted.append(i)
        else:
            seen.add(src)
    out["ln_f"] = _pad_norm(np.asarray(old_params["ln_f"]), od, nd)
    params_n = int(sum(v.size for v in out.values()))
    report = {
        "from": {"d_model": od, "n_layers": ol, "n_heads": oh, "n_kv_heads": okv,
                 "d_ff": off, "max_seq": int(old_cfg["max_seq"]), "head_dim": old_dh,
                 "rope_base": old_rope},
        "to": {"d_model": nd, "n_layers": nl, "n_heads": nh, "n_kv_heads": nkv,
               "d_ff": nff, "max_seq": int(new_cfg["max_seq"]), "head_dim": new_dh,
               "rope_base": new_rope},
        "layer_map": layer_map,
        "inserted_layers": inserted,
        "new_capacity_init": "small_random_nonzero",
        "new_capacity_std": float(new_std),
        "inserted_output_scale": float(inserted_output_scale),
        "growth_seed": int(seed),
        "compensation": {
            "rmsnorm_old_dim_scale": (float(od) / float(nd)) ** 0.5,
            "wq_scale": qk_scale,
            "rope_base_effective": new_rope,
        },
        "params": params_n,
        "strict_function_preserving_for_old_layers": False,
        "note": "新增宽度/头/MLP 单元与插入层输出采用小幅非零初始化，避免零梯度死区；候选未训练，不得覆盖线上 model.npz。",
    }
    return out, report


def save_growth_report(report: dict, path: str | Path) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)
