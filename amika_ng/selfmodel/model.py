"""Amika 自研微型语言模型（纯 NumPy 手写，原创实现，不包含任何开源模型代码）。

架构（2026-12-27 起写死，不再有任何开关）：
  * SwiGLU 门控前馈（`y = SiLU(xW1) ⊙ (xWg) · W2`）；
  * GQA 分组查询注意力，KV 头数固定为 Q 头数的 1/2（`GQA_GROUP = 2`）；
  * 词表头与输入嵌入共享同一张表（`logits = xf @ wte.T`）；
  * 损失 = 交叉熵 + 标签平滑 0.02 + z-loss 1e-3（写进损失解析式，不是训练参数）。
其余：RMSNorm、RoPE、因果掩码、KV 缓存增量解码、AdamW。所有前向/反向代码均为本工程原创手写，
不依赖 PyTorch / TensorFlow / transformers / llama.cpp 等任何第三方模型代码。

特性：
  * 训练：手写反向传播（有限差分梯度校验通过），支持 prompt 掩码（-100 不计损失）；
  * 推理：KV Cache 逐 token 解码，温度 / top-k / top-p / 重复惩罚采样，返回每个 token 的对数概率；
  * 序列化：自有格式 .npz（权重数组 + JSON 元信息），float32 存储。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np

IGNORE_INDEX = -100

# ---- 写死的架构常数：改它们等于改架构，必须重训并重跑对照 ----
GQA_GROUP = 2            # Q 头 : KV 头 = 2 : 1
LABEL_SMOOTHING = 0.02
Z_LOSS = 1e-3

DEFAULT_MODEL_CONFIG = {
    "vocab_size": 800,     # 训练时按分词器实际词表写入
    "d_model": 64,
    "n_layers": 2,
    "n_heads": 4,
    "d_ff": 160,
    "max_seq": 128,
    "rope_base": 10000.0,
    "eps": 1e-5,
    "act_limit": 0.0,      # FFN 预激活限幅（0=关闭）；保留是为了兼容旧权重的读取路径
}


# ---------------------------------------------------------------------------- 基础算子（原创实现）
def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    m = np.max(x, axis=axis, keepdims=True)
    e = np.exp(x - m)
    return e / np.sum(e, axis=axis, keepdims=True)


def _gelu(x: np.ndarray) -> np.ndarray:
    c = 0.7978845608028654  # sqrt(2/pi)
    return 0.5 * x * (1.0 + np.tanh(c * (x + 0.044715 * x * x * x)))


def _gelu_backward(x: np.ndarray, dy: np.ndarray) -> np.ndarray:
    c = 0.7978845608028654
    inner = c * (x + 0.044715 * x * x * x)
    t = np.tanh(inner)
    dt = 1.0 - t * t
    d_inner = c * (1.0 + 3.0 * 0.044715 * x * x)
    return dy * (0.5 * (1.0 + t) + 0.5 * x * dt * d_inner)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    out = np.empty_like(x)
    pos = x >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-x[pos]))
    ex = np.exp(x[~pos])
    out[~pos] = ex / (1.0 + ex)
    return out


def _silu(x: np.ndarray) -> np.ndarray:
    """SiLU / swish：SwiGLU 门控单元用的激活。"""
    return x * _sigmoid(x)


def _silu_backward(x: np.ndarray, dy: np.ndarray) -> np.ndarray:
    s = _sigmoid(x)
    return dy * (s * (1.0 + x * (1.0 - s)))


def _rmsnorm(x: np.ndarray, g: np.ndarray, eps: float):
    ms = np.mean(x * x, axis=-1, keepdims=True)
    inv = 1.0 / np.sqrt(ms + eps)
    return x * inv * g, (x, inv, g)


def _rmsnorm_backward(dy: np.ndarray, cache) -> tuple[np.ndarray, np.ndarray]:
    x, inv, g = cache
    dim = x.shape[-1]
    dg = np.sum(dy * x * inv, axis=tuple(range(dy.ndim - 1)))
    term = np.sum(dy * g * x, axis=-1, keepdims=True)
    dx = dy * g * inv - x * (term * (inv ** 3) / dim)
    return dx, dg


def _rope_tables(dh: int, max_seq: int, base: float, dtype=np.float32):
    half = dh // 2
    inv_freq = 1.0 / (base ** (np.arange(0, half, dtype=np.float64) * 2.0 / dh))
    pos = np.arange(max_seq, dtype=np.float64)[:, None]
    ang = pos * inv_freq[None, :]
    return np.cos(ang).astype(dtype), np.sin(ang).astype(dtype)


def _rope(x: np.ndarray, cos: np.ndarray, sin: np.ndarray, start: int) -> np.ndarray:
    """x: (B,H,T,Dh)；cos/sin: (max_seq, Dh/2)"""
    half = x.shape[-1] // 2
    T = x.shape[2]
    c = cos[start:start + T][None, None, :, :]
    s = sin[start:start + T][None, None, :, :]
    x1, x2 = x[..., :half], x[..., half:]
    return np.concatenate([x1 * c - x2 * s, x1 * s + x2 * c], axis=-1)


def _rope_backward(dy: np.ndarray, cos: np.ndarray, sin: np.ndarray, start: int) -> np.ndarray:
    half = dy.shape[-1] // 2
    T = dy.shape[2]
    c = cos[start:start + T][None, None, :, :]
    s = sin[start:start + T][None, None, :, :]
    y1, y2 = dy[..., :half], dy[..., half:]
    return np.concatenate([y1 * c + y2 * s, -y1 * s + y2 * c], axis=-1)


def _migrate_legacy_gqa(params: dict, cfg: dict) -> list[str]:
    """兼容旧版落盘的权重布局（只做形状/键补齐，不改架构）。

    1. GQA 之前落盘的 npz 里 `wk`/`wv` 是 (d, d) 全宽；新代码按 (d, kv*Dh) 使用，
       直接加载会在 `reshape(B,T,Hkv,Dh)` 处崩。这里按「每组取第一个头」切成 kv 份——
       语义上等于旧 MHA 的一半头，能继续出词；效果会下降，要好的效果必须重训。
    2. SwiGLU 之前落盘的 npz 没有门控支 `wg`（旧版是单支 FFN）。缺 `wg` 时用 `w1` 复制一份，
       保证 `SiLU(xW1) ⊙ (xWg) · W2` 可跑（等价于 SiLU(a)·a·W2 的旧近似），同样需重训才恢复质量。
    """
    d = int(cfg["d_model"])
    H = int(cfg["n_heads"])
    Hkv = int(cfg["n_kv_heads"])
    rep = H // Hkv
    dh = d // H
    migrated: list[str] = []
    for li in range(int(cfg["n_layers"])):
        if rep > 1:
            for name in ("wk", "wv"):
                key = f"l{li}.{name}"
                w = params.get(key)
                if w is None or w.ndim != 2:
                    continue
                if w.shape == (d, Hkv * dh):
                    continue
                if w.shape == (d, d):
                    params[key] = np.ascontiguousarray(
                        w.reshape(d, H, dh)[:, ::rep, :].reshape(d, Hkv * dh))
                    migrated.append(key)
                    continue
                raise ValueError(f"{key} 形状 {w.shape} 与架构不符（期望 ({d}, {Hkv * dh})）")
        gate = f"l{li}.wg"
        val = f"l{li}.w1"
        if gate not in params and val in params:
            params[gate] = np.array(params[val], copy=True)
            migrated.append(gate)
    return migrated


class SelfLM:
    """自研 decoder-only 小语言模型（参数 + 前向 / 反向 / 采样）。"""

    def __init__(self, config: Optional[dict] = None, *, seed: int = 20261220, dtype=np.float32, params: Optional[dict] = None):
        cfg = dict(DEFAULT_MODEL_CONFIG)
        cfg.update({k: v for k, v in (config or {}).items() if k in DEFAULT_MODEL_CONFIG})
        for k in ("vocab_size", "d_model", "n_layers", "n_heads", "d_ff", "max_seq"):
            cfg[k] = int(cfg[k])
        cfg["rope_base"] = float(cfg["rope_base"])
        cfg["eps"] = float(cfg["eps"])
        if cfg["d_model"] % cfg["n_heads"] != 0:
            raise ValueError("d_model 必须能被 n_heads 整除")
        cfg["n_kv_heads"] = max(1, cfg["n_heads"] // GQA_GROUP)
        if cfg["n_heads"] % cfg["n_kv_heads"] != 0:
            raise ValueError("Q 头数必须能被 KV 头数整除")
        self.cfg = cfg
        self.dtype = dtype
        self.dh = cfg["d_model"] // cfg["n_heads"]
        self.cos, self.sin = _rope_tables(self.dh, max(cfg["max_seq"], 1), cfg["rope_base"], dtype)
        self.meta: dict = {}
        self.params: dict[str, np.ndarray] = {}
        if params is not None:
            self.params = {k: np.asarray(v, dtype=dtype) for k, v in params.items()}
        else:
            self._init_params(seed)

    # ------------------------------------------------------------------ 初始化
    def _init_params(self, seed: int) -> None:
        rng = np.random.default_rng(int(seed))
        c = self.cfg
        d, V, ff, L = c["d_model"], c["vocab_size"], c["d_ff"], c["n_layers"]
        kv = c["n_kv_heads"] * self.dh
        out_std = 0.02 / math.sqrt(max(1, 2 * L))
        p: dict[str, np.ndarray] = {}
        p["wte"] = (rng.normal(0.0, 0.02, size=(V, d))).astype(self.dtype)
        for i in range(L):
            p[f"l{i}.ln1"] = np.ones(d, dtype=self.dtype)
            p[f"l{i}.wq"] = rng.normal(0.0, 0.02, size=(d, d)).astype(self.dtype)
            # GQA：K/V 只投影到 kv 维（Q 头数的一半），KV 缓存随之减半
            p[f"l{i}.wk"] = rng.normal(0.0, 0.02, size=(d, kv)).astype(self.dtype)
            p[f"l{i}.wv"] = rng.normal(0.0, 0.02, size=(d, kv)).astype(self.dtype)
            p[f"l{i}.wo"] = rng.normal(0.0, out_std, size=(d, d)).astype(self.dtype)
            p[f"l{i}.ln2"] = np.ones(d, dtype=self.dtype)
            # SwiGLU：门控支 wg + 值支 w1，两路逐元素相乘后过 w2
            p[f"l{i}.w1"] = rng.normal(0.0, 0.02, size=(d, ff)).astype(self.dtype)
            p[f"l{i}.wg"] = rng.normal(0.0, 0.02, size=(d, ff)).astype(self.dtype)
            p[f"l{i}.w2"] = rng.normal(0.0, out_std, size=(ff, d)).astype(self.dtype)
        p["ln_f"] = np.ones(d, dtype=self.dtype)
        self.params = p

    @property
    def n_params(self) -> int:
        return int(sum(int(v.size) for v in self.params.values()))

    def summary(self) -> dict:
        c = self.cfg
        return {
            "vocab_size": c["vocab_size"], "d_model": c["d_model"], "n_layers": c["n_layers"],
            "n_heads": c["n_heads"], "d_ff": c["d_ff"], "max_seq": c["max_seq"],
            "params": self.n_params, "meta": dict(self.meta),
        }

    # ------------------------------------------------------------------ 前向
    def forward(self, ids: np.ndarray, *, cache=None, start_pos: int = 0, tape: Optional[list] = None) -> np.ndarray:
        """ids: (B,T) int。返回 logits (B,T,V)。cache 为 KV 缓存列表 [[K,V], ...]（B,H,max_seq,Dh）。"""
        c = self.cfg
        ids = np.asarray(ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        B, T = ids.shape
        d, H, Dh, eps = c["d_model"], c["n_heads"], self.dh, c["eps"]
        Hkv = c["n_kv_heads"]
        rep = H // Hkv
        P = self.params
        x = P["wte"][ids]                                  # (B,T,d)
        scale = 1.0 / math.sqrt(Dh)
        for li in range(c["n_layers"]):
            pre = f"l{li}."
            h, ln1_cache = _rmsnorm(x, P[pre + "ln1"], eps)
            q = h @ P[pre + "wq"]
            k = h @ P[pre + "wk"]                              # (B,T,Hkv*Dh)
            v = h @ P[pre + "wv"]
            q = q.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)   # (B,H,T,Dh)
            k = k.reshape(B, T, Hkv, Dh).transpose(0, 2, 1, 3)  # (B,Hkv,T,Dh)
            v = v.reshape(B, T, Hkv, Dh).transpose(0, 2, 1, 3)
            q = _rope(q, self.cos, self.sin, start_pos)
            k = _rope(k, self.cos, self.sin, start_pos)
            if cache is not None:
                K, Vc = cache[li]
                K[:, :, start_pos:start_pos + T, :] = k
                Vc[:, :, start_pos:start_pos + T, :] = v
                k_all = K[:, :, :start_pos + T, :]
                v_all = Vc[:, :, :start_pos + T, :]
            else:
                k_all, v_all = k, v
            Tk = k_all.shape[2]
            # GQA：KV 头按组广播到 Q 头（只在算分时扩展，缓存与参数始终是 kv 份）
            k_rep = np.repeat(k_all, rep, axis=1)
            v_rep = np.repeat(v_all, rep, axis=1)
            scores = np.einsum("bhtd,bhsd->bhts", q, k_rep) * scale
            qpos = start_pos + np.arange(T)[:, None]
            kpos = np.arange(Tk)[None, :]
            mask = kpos > qpos                                       # (T,Tk)
            scores = np.where(mask[None, None, :, :], -1e9, scores)
            p = _softmax(scores, axis=-1)
            ctx = np.einsum("bhts,bhsd->bthd", p, v_rep)             # (B,T,H,Dh)
            attn_in = ctx.reshape(B, T, d)
            x_mid = x + attn_in @ P[pre + "wo"]
            h2, ln2_cache = _rmsnorm(x_mid, P[pre + "ln2"], eps)
            a_raw = h2 @ P[pre + "w1"]
            lim = float(c.get("act_limit") or 0.0)
            a = np.clip(a_raw, -lim, lim) if lim > 0 else a_raw
            g_raw = h2 @ P[pre + "wg"]
            u = _silu(a) * g_raw                                     # SwiGLU 门控
            x = x_mid + u @ P[pre + "w2"]
            if tape is not None:
                tape.append({
                    "x_in": None,
                    "ln1_cache": ln1_cache, "h": h, "q": q, "k_all": k_all, "v_all": v_all, "p": p,
                    "k_rep": k_rep, "v_rep": v_rep,
                    "attn_in": attn_in, "x_mid": x_mid, "ln2_cache": ln2_cache, "h2": h2,
                    "a": a, "a_raw": a_raw, "g_raw": g_raw, "u": u,
                })
                tape[-1]["x_prev"] = ln1_cache[0]
        xf, lnf_cache = _rmsnorm(x, P["ln_f"], eps)
        logits = xf @ P["wte"].T
        if tape is not None:
            tape.append({"lnf_cache": lnf_cache, "xf": xf, "ids": ids})
        return logits

    # ------------------------------------------------------------------ 损失 + 反向
    def loss_and_grads(self, ids: np.ndarray, targets: np.ndarray) -> tuple[float, dict]:
        """ids/targets: (B,T)。targets 中 IGNORE_INDEX 不计入损失。返回 (平均交叉熵损失, 梯度字典)。"""
        ids = np.asarray(ids, dtype=np.int64)
        targets = np.asarray(targets, dtype=np.int64)
        if ids.ndim == 1:
            ids, targets = ids[None, :], targets[None, :]
        B, T = ids.shape
        c = self.cfg
        d, H, Dh, eps = c["d_model"], c["n_heads"], self.dh, c["eps"]
        P = self.params
        tape: list = []
        logits = self.forward(ids, tape=tape)
        final = tape[-1]
        xf = final["xf"]
        lnf_cache = final["lnf_cache"]
        V = c["vocab_size"]
        logits2 = logits.reshape(-1, V)
        tg = targets.reshape(-1)
        valid = tg != IGNORE_INDEX
        n_valid = int(valid.sum())
        if n_valid == 0:
            return 0.0, {k: np.zeros_like(v) for k, v in P.items()}
        probs = _softmax(logits2[valid], axis=-1)
        rows = np.arange(n_valid)
        tgv = tg[valid]
        # 损失写死为：交叉熵 + 标签平滑(LABEL_SMOOTHING) + z-loss(Z_LOSS * lse^2)
        lse = np.log(np.sum(np.exp(logits2[valid] - logits2[valid].max(axis=1, keepdims=True)),
                            axis=1)) + logits2[valid].max(axis=1)
        nll = -np.log(np.maximum(probs[rows, tgv], 1e-12))
        smooth = -np.mean(np.log(np.maximum(probs, 1e-12)), axis=1)
        loss_vec = (1.0 - LABEL_SMOOTHING) * nll + LABEL_SMOOTHING * smooth
        z_vec = Z_LOSS * (lse ** 2)
        loss = float(np.mean(loss_vec + z_vec))
        dlogits = np.zeros_like(logits2)
        dl = probs.copy()
        dl[rows, tgv] -= 1.0
        dl = (1.0 - LABEL_SMOOTHING) * dl + LABEL_SMOOTHING * (probs - 1.0 / V)
        dl += (2.0 * Z_LOSS * lse)[:, None] * probs
        dl /= n_valid
        dlogits[valid] = dl
        dlogits = dlogits.reshape(B, T, V).astype(self.dtype)

        grads: dict[str, np.ndarray] = {k: np.zeros_like(v) for k, v in P.items()}
        # 输出头（权重与 wte 共享）
        grads["wte"] += dlogits.reshape(-1, V).T @ xf.reshape(-1, d)
        dxf = dlogits @ P["wte"]
        dx, dlnf = _rmsnorm_backward(dxf, lnf_cache)
        grads["ln_f"] += dlnf

        scale = 1.0 / math.sqrt(Dh)
        Hkv = c["n_kv_heads"]
        rep = H // Hkv
        for li in range(c["n_layers"] - 1, -1, -1):
            pre = f"l{li}."
            t = tape[li]
            h = t["h"]
            h2 = t["h2"]
            a = t["a"]
            u = t["u"]
            attn_in = t["attn_in"]
            p = t["p"]
            q, k_all, v_all = t["q"], t["k_all"], t["v_all"]
            k_rep = t["k_rep"]
            v_rep = t["v_rep"]
            # ---- MLP 残差（SwiGLU）----
            grads[pre + "w2"] += u.reshape(-1, c["d_ff"]).T @ dx.reshape(-1, d)
            du = dx @ P[pre + "w2"].T                          # (B,T,ff)
            d_act = du * t["g_raw"]                            # 对 SiLU(a) 的梯度
            d_g = du * _silu(a)                                # 对门控支 wg 的梯度
            da = _silu_backward(a, d_act)
            lim = float(c.get("act_limit") or 0.0)
            if lim > 0:
                da = da * (np.abs(t["a_raw"]) < lim)   # 限幅区外梯度为 0
            grads[pre + "w1"] += h2.reshape(-1, d).T @ da.reshape(-1, c["d_ff"])
            grads[pre + "wg"] += h2.reshape(-1, d).T @ d_g.reshape(-1, c["d_ff"])
            dh2 = da @ P[pre + "w1"].T + d_g @ P[pre + "wg"].T
            dx_mid_from_mlp, dln2 = _rmsnorm_backward(dh2, t["ln2_cache"])
            grads[pre + "ln2"] += dln2
            dx_mid = dx + dx_mid_from_mlp                    # 对 x_mid 的总梯度
            # ---- 注意力残差（GQA）----
            grads[pre + "wo"] += attn_in.reshape(-1, d).T @ dx_mid.reshape(-1, d)
            d_attn_in = dx_mid @ P[pre + "wo"].T               # (B,T,d)
            dctx = d_attn_in.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)   # (B,H,T,Dh)
            dp = np.einsum("bhtd,bhsd->bhts", dctx, v_rep)     # (B,H,T,Tk)
            dot = np.sum(dp * p, axis=-1, keepdims=True)
            dsc = p * (dp - dot)                               # softmax 反向
            dscores = dsc * scale
            dq = np.einsum("bhts,bhsd->bhtd", dscores, k_rep)              # (B,H,T,Dh)
            dk_rep = np.einsum("bhts,bhtd->bhsd", dscores, q)              # (B,H,Tk,Dh)
            dv_rep = np.einsum("bhts,bhtd->bhsd", p, dctx)                 # (B,H,Tk,Dh)
            if rep > 1:  # 同一 KV 头被 rep 个 Q 头共享 → 梯度按组求和
                shp = dk_rep.shape
                dk_all = dk_rep.reshape(shp[0], Hkv, rep, shp[2], shp[3]).sum(axis=2)
                dv_all = dv_rep.reshape(shp[0], Hkv, rep, shp[2], shp[3]).sum(axis=2)
            else:
                dk_all, dv_all = dk_rep, dv_rep
            dq = _rope_backward(dq, self.cos, self.sin, 0)
            dk_all = _rope_backward(dk_all, self.cos, self.sin, 0)
            dq_flat = dq.transpose(0, 2, 1, 3).reshape(B, T, d)
            dk_flat = dk_all.transpose(0, 2, 1, 3).reshape(B, T, Hkv * Dh)
            dv_flat = dv_all.transpose(0, 2, 1, 3).reshape(B, T, Hkv * Dh)
            grads[pre + "wq"] += h.reshape(-1, d).T @ dq_flat.reshape(-1, d)
            grads[pre + "wk"] += h.reshape(-1, d).T @ dk_flat.reshape(-1, Hkv * Dh)
            grads[pre + "wv"] += h.reshape(-1, d).T @ dv_flat.reshape(-1, Hkv * Dh)
            dh = dq_flat @ P[pre + "wq"].T + dk_flat @ P[pre + "wk"].T + dv_flat @ P[pre + "wv"].T
            dx_prev_from_ln1, dln1 = _rmsnorm_backward(dh, t["ln1_cache"])
            grads[pre + "ln1"] += dln1
            dx = dx_mid + dx_prev_from_ln1
        # 输入嵌入（权重与输出头共享 → 分散累加）
        np.add.at(grads["wte"], ids.reshape(-1), dx.reshape(-1, d))
        return loss, grads

    # ------------------------------------------------------------------ 推理采样
    def _new_cache(self, batch: int = 1):
        c = self.cfg
        kv_heads = c.get("n_kv_heads") or c["n_heads"]
        return [[np.zeros((batch, kv_heads, c["max_seq"], self.dh), dtype=self.dtype),
                 np.zeros((batch, kv_heads, c["max_seq"], self.dh), dtype=self.dtype)]
                for _ in range(c["n_layers"])]

    def generate(self, prompt_ids, *, max_new_tokens: int = 64, temperature: float = 0.8,
                 top_k: int = 40, top_p: float = 0.92, repetition_penalty: float = 1.08,
                 seed: Optional[int] = None, stop_ids=None) -> dict:
        """自回归生成：返回 {ids, text_ids(不含提示), logprobs, mean_logprob, prompt_tokens, finish}。"""
        max_seq = self.cfg["max_seq"]
        ids = [int(i) for i in prompt_ids]
        if not ids:
            return {"ids": [], "logprobs": [], "mean_logprob": 0.0, "prompt_tokens": 0, "finish": "empty"}
        if len(ids) > max_seq - 1:
            ids = ids[-(max_seq - 1):]
        stop = set(int(s) for s in (stop_ids or ()))
        rng = np.random.default_rng(seed)
        cache = self._new_cache(1)
        logits = self.forward(np.array([ids], dtype=np.int64), cache=cache, start_pos=0)
        cur = logits[0, -1].astype(np.float64)
        pos = len(ids)
        out: list[int] = []
        logps: list[float] = []
        finish = "length"
        for _ in range(int(max_new_tokens)):
            if pos >= max_seq:
                finish = "context"
                break
            tok, lp = self._sample(cur, temperature, top_k, top_p, repetition_penalty, out, rng)
            out.append(tok)
            logps.append(lp)
            if tok in stop:
                finish = "stop"
                break
            if pos >= max_seq:
                finish = "context"
                break
            logits = self.forward(np.array([[tok]], dtype=np.int64), cache=cache, start_pos=pos)
            cur = logits[0, -1].astype(np.float64)
            pos += 1
        mean_lp = float(np.mean(logps)) if logps else 0.0
        return {"ids": ids + out, "logprobs": logps, "mean_logprob": mean_lp,
                "prompt_tokens": len(ids), "completion_tokens": len(out), "finish": finish, "new_ids": out}

    @staticmethod
    def _sample(cur: np.ndarray, temperature: float, top_k: int, top_p: float,
                repetition_penalty: float, prev: list[int], rng) -> tuple[int, float]:
        logits = np.array(cur, dtype=np.float64, copy=True)
        if repetition_penalty and repetition_penalty != 1.0:
            for t in set(prev):
                if 0 <= t < logits.size:
                    logits[t] = logits[t] / repetition_penalty if logits[t] > 0 else logits[t] * repetition_penalty
        if temperature is None or temperature <= 1e-6:
            # 贪心解码：仍返回所选 token 的真实对数概率（用于置信度评估）
            tok = int(np.argmax(logits))
            m = float(np.max(logits))
            lse = m + math.log(float(np.sum(np.exp(logits - m))))
            return tok, float(logits[tok] - lse)
        logits = logits / float(temperature)
        m = float(np.max(logits))
        logp = logits - m - math.log(float(np.sum(np.exp(logits - m))))
        probs = np.exp(logp)
        if top_k and top_k > 0 and top_k < probs.size:
            idx = np.argpartition(-probs, top_k - 1)[:top_k]
            keep = np.zeros(probs.size, dtype=bool)
            keep[idx] = True
            probs = np.where(keep, probs, 0.0)
        if top_p and 0.0 < top_p < 1.0:
            order = np.argsort(-probs)
            sorted_p = probs[order]
            cum = np.cumsum(sorted_p)
            cut = int(np.searchsorted(cum, top_p)) + 1
            keep_idx = order[:max(1, min(cut, probs.size))]
            mask = np.zeros(probs.size, dtype=bool)
            mask[keep_idx] = True
            probs = np.where(mask, probs, 0.0)
        total = float(probs.sum())
        if total <= 0:
            tok = int(np.argmax(logits))
            return tok, float(logp[tok])
        probs = probs / total
        tok = int(rng.choice(probs.size, p=probs))
        return tok, float(logp[tok])

    # ------------------------------------------------------------------ 序列化
    def save(self, path, *, extra_meta: Optional[dict] = None) -> str:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(self.cfg)
        meta.update(self.meta)
        if extra_meta:
            meta.update(extra_meta)
        arrays = {k: v.astype(np.float32) for k, v in self.params.items()}
        arrays["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
        np.savez_compressed(str(p), **arrays)
        return str(p)

    @classmethod
    def load(cls, path, *, dtype=np.float32) -> "SelfLM":
        z = np.load(str(path), allow_pickle=False)
        meta_json = ""
        if "__meta__" in z.files:
            meta_json = str(z["__meta__"].item())
        meta = json.loads(meta_json) if meta_json else {}
        cfg = {k: meta[k] for k in DEFAULT_MODEL_CONFIG if k in meta}
        params = {k: np.asarray(z[k], dtype=dtype) for k in z.files if k != "__meta__"}
        obj = cls(cfg, dtype=dtype, params=params)
        migrated = _migrate_legacy_gqa(obj.params, obj.cfg)
        if migrated:
            import logging
            logging.getLogger(__name__).warning(
                "GQA 迁移：%s 由全宽 K/V 收窄为 %s 份 KV 头（旧权重，效果会下降，需重训）", path, obj.cfg["n_kv_heads"])
        obj.meta = {k: v for k, v in meta.items() if k not in DEFAULT_MODEL_CONFIG}
        return obj


# ---------------------------------------------------------------------------- 优化器（原创 AdamW）
class AdamW:
    def __init__(self, params: dict, *, lr: float = 3e-3, betas=(0.9, 0.95), eps: float = 1e-8, weight_decay: float = 0.01):
        self.lr = float(lr)
        self.b1, self.b2 = betas
        self.eps = eps
        self.wd = weight_decay
        self.t = 0
        self.m = {k: np.zeros_like(v) for k, v in params.items()}
        self.v = {k: np.zeros_like(v) for k, v in params.items()}

    def step(self, params: dict, grads: dict, lr: Optional[float] = None) -> None:
        self.t += 1
        lr = self.lr if lr is None else float(lr)
        bc1 = 1.0 - self.b1 ** self.t
        bc2 = 1.0 - self.b2 ** self.t
        for k, p in params.items():
            g = grads.get(k)
            if g is None:
                continue
            m, v = self.m[k], self.v[k]
            m *= self.b1
            m += (1.0 - self.b1) * g
            v *= self.b2
            v += (1.0 - self.b2) * (g * g)
            mhat = m / bc1
            vhat = v / bc2
            upd = mhat / (np.sqrt(vhat) + self.eps)
            if self.wd and p.ndim >= 2:
                upd = upd + self.wd * p
            p -= (lr * upd).astype(p.dtype)

    # ---- 断点续训：把优化器内部状态（步数 + 一阶/二阶矩）存下来、再装回去 ----
    # 只按参数名和形状对齐；对不上就整体放弃（返回 False），让调用方退回"新训"，
    # 绝不半套状态混进训练，避免出现"看起来续训成功、其实矩估计错位"的假成功。
    def state_dict(self) -> dict:
        return {"step": int(self.t), "m": dict(self.m), "v": dict(self.v)}

    def load_state_dict(self, state: dict) -> bool:
        m = state.get("m") or {}
        v = state.get("v") or {}
        if set(m) != set(self.m) or set(v) != set(self.v):
            return False
        for k in self.m:
            if np.shape(m[k]) != self.m[k].shape or np.shape(v[k]) != self.v[k].shape:
                return False
        self.m = {k: np.array(m[k], dtype=self.m[k].dtype) for k in self.m}
        self.v = {k: np.array(v[k], dtype=self.v[k].dtype) for k in self.v}
        self.t = int(state.get("step") or 0)
        return True