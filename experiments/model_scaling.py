"""青龙（精神元多模态模型）参数规模阶梯与 80M→3.5B 暖启动转换。

Clean-room 自研实现：只操作 AmikaNG 自己导出的 SpikingLM npz 权重格式，不引用任何
第三方模型源码或权重。参数规模按同构 LIF Transformer（GQA 固定 n_kv_heads=heads//2）
逐级放大，每一步保留可加载的 `__meta__` 和同名前缀权重。

注意：upcycle_npz 只是把旧权重扩展到新形状的暖启动转换（top-left 拷贝 + 新维小随机），
并非训练质量保证；目标规模阶段必须在真实 GPU 上继续训练并通过报告门禁后才算完成。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

# 统一的模型结构基调：沿用 80M 当前验证有效的 LIF Attention 配置。
_BASE_MODEL_OPTS: Dict[str, Any] = {
    "attention_mode": "dualgate",
    "attn_threshold": 12.0,
    "attn_out_threshold": 0.0,
    "attn_power": 2.0,
    "trsg": False,
    "residual_centering": True,
    "branch_norm": False,
    "branch_gain_init": 0.5,
    "surrogate": "atan",
    "surrogate_kappa": 1.0,
    "surrogate_width": 1.0,
    "mp_init": False,
    "mp_momentum": 0.9,
    "neuron_init_spread": 0.0,
    "local_context": True,
    "logit_scale": 0.036084,
    "homeostasis": True,
    "homeo_target": 0.40,
    "homeo_beta": 0.02,
    "homeo_clip": 0.5,
}


def _stage(name: str, *, V: int, d: int, L: int, ff: int, heads: int, max_seq: int,
           target_params: int, min_gpu_mem_gb: float, backend: str,
           steps_per_attempt: int, lr: float, batch: int, seq: int,
           requires_fsdp: bool = False, note: str = "") -> Dict[str, Any]:
    cfg = {
        "vocab_size": V, "d_model": d, "n_layers": L, "n_heads": heads,
        "d_ff": ff, "max_seq": max_seq, "n_kv_heads": max(1, heads // 2),
    }
    return {
        "name": name,
        "target_params": int(target_params),
        "cfg": cfg,
        "model_opts": dict(_BASE_MODEL_OPTS),
        "min_gpu_mem_gb": float(min_gpu_mem_gb),
        "backend": str(backend),
        "steps_per_attempt": int(steps_per_attempt),
        "lr": float(lr),
        "batch": int(batch),
        "seq": int(seq),
        "requires_fsdp": bool(requires_fsdp),
        "note": note,
    }


# 参数计数由 SpikingLM 在 meta device 上实测得到（2027-01-01）。
STAGE_PLAN: List[Dict[str, Any]] = [
    _stage("80m_lif", V=860, d=768, L=12, ff=2048, heads=12, max_seq=1024,
           target_params=79_788_524, min_gpu_mem_gb=15.0, backend="kaggle_t4_dual",
           steps_per_attempt=3600, lr=1.2e-5, batch=4, seq=256,
           note="当前阶段；门禁 val_token_acc >= 0.80 后才允许晋级下一规模。"),
    _stage("200m_lif", V=860, d=1024, L=16, ff=3072, heads=16, max_seq=1024,
           target_params=204_172_316, min_gpu_mem_gb=15.5, backend="kaggle_t4_dual",
           steps_per_attempt=3000, lr=8e-6, batch=2, seq=256,
           note="2×T4 DDP 仅在显存允许时运行；显存不足时自动降 batch 或等待硬件。"),
    _stage("500m_lif", V=860, d=1280, L=20, ff=4096, heads=16, max_seq=1024,
           target_params=416_771_660, min_gpu_mem_gb=24.0, backend="gpu_24g",
           steps_per_attempt=2600, lr=5e-6, batch=2, seq=256,
           note="需要 24GB 单卡（L4/A10）或更大显存；T4 16GB 不提交，避免假训练。"),
    _stage("1b_lif", V=860, d=1536, L=24, ff=5120, heads=24, max_seq=1024,
           target_params=741_179_516, min_gpu_mem_gb=40.0, backend="gpu_40g+",
           steps_per_attempt=2200, lr=3e-6, batch=1, seq=256,
           note="需要 A100 40/80GB 或同等显存。"),
    _stage("2b_lif", V=860, d=2048, L=32, ff=6144, heads=16, max_seq=1024,
           target_params=1_618_466_012, min_gpu_mem_gb=80.0, backend="gpu_80g",
           steps_per_attempt=1800, lr=1.8e-6, batch=1, seq=256, requires_fsdp=True,
           note="单卡 80GB 可尝试 FSDP 全分片；否则等待多卡。"),
    _stage("3_5b_lif", V=860, d=2304, L=48, ff=8192, heads=18, max_seq=1024,
           target_params=3_491_819_420, min_gpu_mem_gb=160.0, backend="gpu_2x80g_fsdp",
           steps_per_attempt=1400, lr=8e-7, batch=1, seq=256, requires_fsdp=True,
           note="3.5B 级别（实测 3.49B 参数），需要 2×80GB 且 FSDP FULL_SHARD / ZeRO-3；"
                "不能用单卡 DDP 或免费 T4 冒充完成。"),
]


def stage_by_name(name: str) -> Dict[str, Any]:
    for st in STAGE_PLAN:
        if st["name"] == name:
            return st
    raise KeyError(f"unknown stage: {name}")


def next_stage(name: str) -> Optional[Dict[str, Any]]:
    for i, st in enumerate(STAGE_PLAN):
        if st["name"] == name:
            return STAGE_PLAN[i + 1] if i + 1 < len(STAGE_PLAN) else None
    raise KeyError(f"unknown stage: {name}")


def _expand_vector(vec: np.ndarray, n: int, fill: float = 1.0) -> np.ndarray:
    out = np.full((n,), fill, dtype=np.float32)
    k = min(len(vec), n)
    out[:k] = vec[:k]
    return out


def _expand_matrix(mat: np.ndarray, new_rows: int, new_cols: int, rng: np.random.Generator,
                   kind: str = "linear") -> np.ndarray:
    """export_npz 约定：矩阵形状为 (in_dim, out_dim)（线性层存转置）。"""
    mat = np.asarray(mat, dtype=np.float32)
    if mat.ndim != 2:
        raise ValueError(f"expected 2D matrix, got {mat.shape}")
    r, c = mat.shape
    if r == new_rows and c == new_cols:
        return mat.copy()
    out = np.zeros((new_rows, new_cols), dtype=np.float32)
    kr, kc = min(r, new_rows), min(c, new_cols)
    # 保持旧块函数近似：输入维增大时按 sqrt(old/new) 缩放，避免新 fan-in 放大激活。
    scale = math.sqrt(float(kr) / float(max(1, new_rows))) if new_rows > r else 1.0
    out[:kr, :kc] = mat[:kr, :kc] * scale
    if new_rows > r or new_cols > c:
        std = 0.02 / math.sqrt(float(max(1, new_rows)))
        if kind == "embed":
            std = float(np.std(mat)) * 0.1 if mat.size else 0.02
        noise = rng.normal(0.0, std, size=(new_rows, new_cols)).astype(np.float32)
        mask = np.zeros((new_rows, new_cols), dtype=bool)
        mask[:kr, :kc] = True
        out[mask] = out[mask] + 0.0
        out[~mask] = noise[~mask]
    return out


def upcycle_npz(src: str | Path, dst: str | Path, target_cfg: Dict[str, Any],
                model_opts: Optional[Dict[str, Any]] = None, seed: int = 20270101) -> Dict[str, Any]:
    """将旧 SpikingLM npz 暖启动转换为 target_cfg 规模的新 npz。"""
    src = Path(src)
    dst = Path(dst)
    z = np.load(str(src), allow_pickle=False)
    old_meta: Dict[str, Any] = {}
    if "__meta__" in z.files:
        try:
            old_meta = json.loads(str(z["__meta__"].item()))
        except Exception:
            old_meta = {}
    old_L = int(old_meta.get("n_layers", 0))
    old_keys = list(z.files)
    layer_keys = set()
    for k in old_keys:
        if k.startswith("l") and "." in k:
            head = k.split(".", 1)[0]
            if head[1:].isdigit():
                layer_keys.add(int(head[1:]))
    if old_L <= 0 and layer_keys:
        old_L = max(layer_keys) + 1
    if old_L <= 0:
        raise ValueError("source npz has no layer weights / n_layers meta")
    new_L = int(target_cfg["n_layers"])
    new_d = int(target_cfg["d_model"])
    new_ff = int(target_cfg["d_ff"])
    V = int(target_cfg["vocab_size"])
    new_heads = int(target_cfg["n_heads"])
    new_kv_dim = max(1, new_heads // 2) * (new_d // new_heads)
    rng = np.random.default_rng(seed)

    p: Dict[str, Any] = {}
    p["wte"] = _expand_matrix(z["wte"], V, new_d, rng, kind="embed")
    for i in range(new_L):
        si = min(old_L - 1, int(i * old_L / float(new_L)))
        # 宽/深均扩展：用源层 si 的权重填充新层 i。
        def g(name: str):
            key = f"l{si}.{name}"
            return z[key] if key in z.files else None

        for norm_name in ("ln1", "ln2"):
            v = g(norm_name)
            if v is not None:
                p[f"l{i}.{norm_name}"] = _expand_vector(v, new_d, 1.0)
        for wname, nr, nc in (
            ("wq", new_d, new_d), ("wk", new_d, new_kv_dim), ("wv", new_d, new_kv_dim),
            ("wo", new_d, new_d), ("w1", new_d, new_ff), ("wg", new_d, new_ff),
            ("w2", new_ff, new_d),
        ):
            v = g(wname)
            if v is not None:
                p[f"l{i}.{wname}"] = _expand_matrix(v, nr, nc, rng)
        prefix = f"l{si}.lif."
        for key in old_keys:
            if key.startswith(prefix):
                p[f"l{i}.lif.{key[len(prefix):]}"] = np.array(z[key], dtype=np.float32)
        for scalar in ("branch_gain1", "branch_gain2"):
            v = g(scalar)
            if v is not None:
                p[f"l{i}.{scalar}"] = np.array(v, dtype=np.float32)
    if "ln_f" in z.files:
        p["ln_f"] = _expand_vector(z["ln_f"], new_d, 1.0)
    if "local.ln" in z.files:
        p["local.ln"] = _expand_vector(z["local.ln"], new_d, 1.0)
    if "local.w" in z.files:
        p["local.w"] = _expand_matrix(z["local.w"], new_d, new_d, rng)
    if "local.tok_w" in z.files:
        p["local.tok_w"] = _expand_matrix(z["local.tok_w"], V, new_d, rng)
    if "local.tok_b" in z.files:
        p["local.tok_b"] = np.array(z["local.tok_b"], dtype=np.float32)

    meta = dict(old_meta)
    meta.update({
        "vocab_size": V, "d_model": new_d, "n_layers": new_L, "n_heads": new_heads,
        "d_ff": new_ff, "max_seq": int(target_cfg.get("max_seq", old_meta.get("max_seq", 1024))),
        "n_kv_heads": max(1, new_heads // 2),
    })
    if model_opts:
        meta.update(model_opts)
    meta.update({
        "upcycled_from": str(src.name),
        "upcycled_to_stage": str(target_cfg.get("name", "")),
        "upcycle_method": "clean-room top-left warm-start + deterministic small random new dims",
        "trained": False,
        "note": "暖启动转换权重，未经该规模训练，不得冒充已完成训练。",
    })
    p["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
    dst.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(str(dst), **p)
    return {
        "src": str(src), "dst": str(dst), "old_layers": old_L, "new_layers": new_L,
        "new_d": new_d, "new_ff": new_ff, "n_arrays": len(p),
        "bytes": int(dst.stat().st_size),
    }
