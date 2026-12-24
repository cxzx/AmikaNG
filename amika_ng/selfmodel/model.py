"""Amika 自研微型语言模型（纯 NumPy 手写，原创实现，不包含任何开源模型代码）。

参考公开论文中的通用架构思想（decoder-only Transformer：RMSNorm、旋转位置编码、因果多头注意力、
GELU 前馈、权重共享词表头、AdamW 优化），但**所有前向/反向/优化器/推理代码均为本工程原创手写**，
不依赖 PyTorch / TensorFlow / transformers / llama.cpp 等任何第三方模型代码。

特性：
  * 训练：手写反向传播（数值梯度校验通过），交叉熵损失，支持 prompt 掩码（-100 不计损失）；
  * 推理：KV Cache 逐 token 解码，温度 / top-k / top-p / 重复惩罚采样，返回每个 token 的对数概率
    （用于混合大脑的「置信度」判断，决定是否升级给本地大模型）；
  * 序列化：自有格式 .npz（权重数组 + JSON 元信息），float32 存储；
  * 规模：默认 tiny（d=64, 2 层, 4 头, ff=160, 上下文 128，约 12 万参数），可在低配 CPU 上从零训练。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np

IGNORE_INDEX = -100

DEFAULT_MODEL_CONFIG = {
    "vocab_size": 800,     # 训练时按分词器实际词表写入
    "d_model": 64,
    "n_layers": 2,
    "n_heads": 4,
    "d_ff": 160,
    "max_seq": 128,
    "rope_base": 10000.0,
    "eps": 1e-5,
    "act_limit": 0.0,      # FFN 预激活限幅（clean-room 借鉴 gpt-oss SwiGLU clamp 思想，0=关闭）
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
        out_std = 0.02 / math.sqrt(max(1, 2 * L))
        p: dict[str, np.ndarray] = {}
        p["wte"] = (rng.normal(0.0, 0.02, size=(V, d))).astype(self.dtype)
        for i in range(L):
            p[f"l{i}.ln1"] = np.ones(d, dtype=self.dtype)
            p[f"l{i}.wq"] = rng.normal(0.0, 0.02, size=(d, d)).astype(self.dtype)
            p[f"l{i}.wk"] = rng.normal(0.0, 0.02, size=(d, d)).astype(self.dtype)
            p[f"l{i}.wv"] = rng.normal(0.0, 0.02, size=(d, d)).astype(self.dtype)
            p[f"l{i}.wo"] = rng.normal(0.0, out_std, size=(d, d)).astype(self.dtype)
            p[f"l{i}.ln2"] = np.ones(d, dtype=self.dtype)
            p[f"l{i}.w1"] = rng.normal(0.0, 0.02, size=(d, ff)).astype(self.dtype)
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
        P = self.params
        x = P["wte"][ids]                                  # (B,T,d)
        scale = 1.0 / math.sqrt(Dh)
        for li in range(c["n_layers"]):
            pre = f"l{li}."
            h, ln1_cache = _rmsnorm(x, P[pre + "ln1"], eps)
            q = h @ P[pre + "wq"]
            k = h @ P[pre + "wk"]
            v = h @ P[pre + "wv"]
            q = q.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)   # (B,H,T,Dh)
            k = k.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
            v = v.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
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
            scores = np.einsum("bhtd,bhsd->bhts", q, k_all) * scale
            qpos = start_pos + np.arange(T)[:, None]
            kpos = np.arange(Tk)[None, :]
            mask = kpos > qpos                                       # (T,Tk)
            scores = np.where(mask[None, None, :, :], -1e9, scores)
            p = _softmax(scores, axis=-1)
            ctx = np.einsum("bhts,bhsd->bthd", p, v_all)             # (B,T,H,Dh)
            attn_in = ctx.reshape(B, T, d)
            x_mid = x + attn_in @ P[pre + "wo"]
            h2, ln2_cache = _rmsnorm(x_mid, P[pre + "ln2"], eps)
            a_raw = h2 @ P[pre + "w1"]
            lim = float(c.get("act_limit") or 0.0)
            a = np.clip(a_raw, -lim, lim) if lim > 0 else a_raw
            u = _gelu(a)
            x = x_mid + u @ P[pre + "w2"]
            if tape is not None:
                tape.append({
                    "x_in": x_mid - (attn_in @ P[pre + "wo"]) if False else None,  # 占位，下面写入真实值
                    "ln1_cache": ln1_cache, "h": h, "q": q, "k_all": k_all, "v_all": v_all, "p": p,
                    "attn_in": attn_in, "x_mid": x_mid, "ln2_cache": ln2_cache, "h2": h2,
                    "a": a, "a_raw": a_raw, "u": u,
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
        loss = float(-np.mean(np.log(np.maximum(probs[rows, tg[valid]], 1e-12))))
        dlogits = np.zeros_like(logits2)
        dl = probs
        dl[rows, tg[valid]] -= 1.0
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
            # ---- MLP 残差 ----
            d_w2 = u.reshape(-1, c["d_ff"]).T @ dx.reshape(-1, d)
            grads[pre + "w2"] += d_w2.astype(self.dtype)
            du = dx @ P[pre + "w2"].T
            da = _gelu_backward(a, du)
            lim = float(c.get("act_limit") or 0.0)
            if lim > 0:
                da = da * (np.abs(t["a_raw"]) < lim)   # 限幅区外梯度为 0
            grads[pre + "w1"] += h2.reshape(-1, d).T @ da.reshape(-1, c["d_ff"])
            dh2 = da @ P[pre + "w1"].T
            dx_mid_from_mlp, dln2 = _rmsnorm_backward(dh2, t["ln2_cache"])
            grads[pre + "ln2"] += dln2
            dx_mid = dx + dx_mid_from_mlp                    # 对 x_mid 的总梯度
            # ---- 注意力残差 ----
            grads[pre + "wo"] += attn_in.reshape(-1, d).T @ dx_mid.reshape(-1, d)
            d_attn_in = dx_mid @ P[pre + "wo"].T               # (B,T,d)
            dctx = d_attn_in.reshape(B, T, H, Dh).transpose(0, 2, 1, 3)   # (B,H,T,Dh)
            dp = np.einsum("bhtd,bhsd->bhts", dctx, v_all)     # (B,H,T,Tk)
            dot = np.sum(dp * p, axis=-1, keepdims=True)
            dsc = p * (dp - dot)                               # softmax 反向
            dscores = dsc * scale
            dq = np.einsum("bhts,bhsd->bhtd", dscores, k_all)              # (B,H,T,Dh)
            dk = np.einsum("bhts,bhtd->bhsd", dscores, q)                  # (B,H,Tk,Dh)
            dv = np.einsum("bhts,bhtd->bhsd", p, dctx)                     # (B,H,Tk,Dh)
            dq = _rope_backward(dq, self.cos, self.sin, 0)
            dk = _rope_backward(dk, self.cos, self.sin, 0)
            dq_flat = dq.transpose(0, 2, 1, 3).reshape(B, T, d)
            dk_flat = dk.transpose(0, 2, 1, 3).reshape(B, T, d)
            dv_flat = dv.transpose(0, 2, 1, 3).reshape(B, T, d)
            grads[pre + "wq"] += h.reshape(-1, d).T @ dq_flat.reshape(-1, d)
            grads[pre + "wk"] += h.reshape(-1, d).T @ dk_flat.reshape(-1, d)
            grads[pre + "wv"] += h.reshape(-1, d).T @ dv_flat.reshape(-1, d)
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
        return [[np.zeros((batch, c["n_heads"], c["max_seq"], self.dh), dtype=self.dtype),
                 np.zeros((batch, c["n_heads"], c["max_seq"], self.dh), dtype=self.dtype)]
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