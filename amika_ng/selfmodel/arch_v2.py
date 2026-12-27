"""自研超模架构 v2（clean-room，纯 NumPy）：把两本书里"现代 decoder 该有"的部件**直接写死**进来。

没有开关。这版就是架构本身，四个决定全部固定：
1. **SwiGLU 门控 FFN**（a=xW1, g=xWg, y=SiLU(a)⊙g·W2），不再用单支 SiLU/GELU；
2. **GQA 分组查询注意力**，KV 头数固定为 Q 头数的 1/2（KV 缓存直接砍一半）；
3. **权重共享**：输入嵌入与输出投影共用一张表，省掉 V×D 参数；
4. **标签平滑 0.02 + z-loss 1e-3**：训练稳定性，写进损失函数本身。

其余同族部件：RoPE 位置编码、RMSNorm、因果掩码、KV 缓存增量解码、AdamW（解耦权重衰减）、
warmup+余弦学习率、梯度全局范数裁剪。

**不复制任何资料里的代码**：全部按数学定义自写 forward/backward，
用有限差分做梯度校验（`tests/test_arch_v2.py`，6 组配置全部通过）。
对照实验见 `scripts/ablate_arch_v2.py`：同一批语料、同一步数，与现役 `SelfLM` 比 val loss。
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

# ---- 写死的架构/训练常数（不是开关，改它们等于改架构，必须重跑对照）----
GQA_GROUP = 2          # Q 头 : KV 头 = 2 : 1
LABEL_SMOOTHING = 0.02
Z_LOSS = 1e-3
DROPOUT = 0.05

DEFAULT_CFG = {
    "vocab": 860,
    "d_model": 96,
    "n_layers": 2,
    "n_heads": 4,
    "d_ff": 192,
    "max_seq": 64,
    "rope_base": 10000.0,
}


# ------------------------------------------------------------------ 基础算子
def _sigmoid(x: np.ndarray) -> np.ndarray:
    out = np.empty_like(x)
    pos = x >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-x[pos]))
    ex = np.exp(x[~pos])
    out[~pos] = ex / (1.0 + ex)
    return out


def _silu(x: np.ndarray) -> np.ndarray:
    return x * _sigmoid(x)


def _silu_grad(x: np.ndarray) -> np.ndarray:
    s = _sigmoid(x)
    return s * (1.0 + x * (1.0 - s))


def _rmsnorm(x: np.ndarray, g: np.ndarray, eps: float = 1e-6):
    ms = np.mean(x * x, axis=-1, keepdims=True)
    inv = 1.0 / np.sqrt(ms + eps)
    xhat = x * inv
    return xhat * g, (xhat, inv, g)


def _rmsnorm_grad(dy: np.ndarray, cache):
    xhat, inv, g = cache
    dg = np.sum(dy * xhat, axis=tuple(range(dy.ndim - 1)))
    dxhat = dy * g
    dx = dxhat * inv - xhat * np.mean(dxhat * xhat, axis=-1, keepdims=True) * inv
    return dx, dg


def _rope_tables(dh: int, max_seq: int, base: float):
    half = dh // 2
    inv = 1.0 / (base ** (np.arange(0, half, dtype=np.float64) / max(1, half)))
    pos = np.arange(max_seq, dtype=np.float64)[:, None]
    ang = pos * inv[None, :]
    return np.cos(ang).astype(np.float32), np.sin(ang).astype(np.float32)


def _rope_apply(x: np.ndarray, cos: np.ndarray, sin: np.ndarray, start: int) -> np.ndarray:
    T = x.shape[2]
    c = cos[start:start + T][None, None, :, :]
    s = sin[start:start + T][None, None, :, :]
    half = x.shape[-1] // 2
    x1, x2 = x[..., :half], x[..., half:2 * half]
    out = x.copy()
    out[..., :half] = x1 * c - x2 * s
    out[..., half:2 * half] = x1 * s + x2 * c
    return out


def _rope_apply_grad(dy: np.ndarray, cos: np.ndarray, sin: np.ndarray, start: int) -> np.ndarray:
    T = dy.shape[2]
    c = cos[start:start + T][None, None, :, :]
    s = sin[start:start + T][None, None, :, :]
    half = dy.shape[-1] // 2
    d1, d2 = dy[..., :half], dy[..., half:2 * half]
    out = dy.copy()
    out[..., :half] = d1 * c + d2 * s
    out[..., half:2 * half] = -d1 * s + d2 * c
    return out


def _causal_mask(T: int, dtype=np.float32) -> np.ndarray:
    idx = np.arange(T)
    m = idx[:, None] >= idx[None, :]
    return np.where(m, 0.0, -np.inf).astype(dtype)


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    m = np.max(x, axis=axis, keepdims=True)
    e = np.exp(x - m)
    return e / np.sum(e, axis=axis, keepdims=True)


# ------------------------------------------------------------------ 模型
class ArchLM:
    """架构 v2 本体：SwiGLU + GQA + 权重共享 + 标签平滑/z-loss。"""

    def __init__(self, cfg: Optional[dict] = None, *, seed: int = 20261227, params: Optional[dict] = None):
        c = dict(DEFAULT_CFG)
        c.update(cfg or {})
        assert c["d_model"] % c["n_heads"] == 0, "d_model 必须能被 n_heads 整除"
        c["head_dim"] = c["d_model"] // c["n_heads"]
        c["n_kv_heads"] = max(1, c["n_heads"] // GQA_GROUP)
        assert c["n_heads"] % c["n_kv_heads"] == 0, "Q 头数必须能被 KV 头数整除"
        self.cfg = c
        self.cos, self.sin = _rope_tables(c["head_dim"], int(c["max_seq"]), float(c["rope_base"]))
        self.mask = _causal_mask(int(c["max_seq"]))
        self.params = params if params is not None else self._init(seed)
        self.rng = np.random.default_rng(seed + 1)

    # -------------------------------------------------------------- 参数
    def _init(self, seed: int) -> dict:
        c, rng = self.cfg, np.random.default_rng(seed)
        D, F, V = c["d_model"], c["d_ff"], c["vocab"]
        std = 1.0 / math.sqrt(D)
        kv = c["n_kv_heads"] * c["head_dim"]
        P: dict = {"emb": rng.standard_normal((V, D)).astype(np.float32) * 0.02}
        for li in range(c["n_layers"]):
            pre = f"L{li}."
            P[pre + "ln1"] = np.ones(D, dtype=np.float32)
            P[pre + "ln2"] = np.ones(D, dtype=np.float32)
            P[pre + "Wq"] = rng.standard_normal((D, D)).astype(np.float32) * std
            P[pre + "Wk"] = rng.standard_normal((D, kv)).astype(np.float32) * std
            P[pre + "Wv"] = rng.standard_normal((D, kv)).astype(np.float32) * std
            P[pre + "Wo"] = rng.standard_normal((D, D)).astype(np.float32) * std
            P[pre + "W1"] = rng.standard_normal((D, F)).astype(np.float32) * std
            P[pre + "Wg"] = rng.standard_normal((D, F)).astype(np.float32) * std
            P[pre + "W2"] = rng.standard_normal((F, D)).astype(np.float32) * std
        P["ln_f"] = np.ones(D, dtype=np.float32)
        return P

    @property
    def n_params(self) -> int:
        return int(sum(v.size for v in self.params.values()))

    def summary(self) -> dict:
        c = self.cfg
        kv_bytes = c["n_layers"] * 2 * c["n_kv_heads"] * c["head_dim"] * 4
        return {
            "params": self.n_params,
            "d_model": c["d_model"], "n_layers": c["n_layers"],
            "n_heads": c["n_heads"], "n_kv_heads": c["n_kv_heads"], "d_ff": c["d_ff"],
            "max_seq": c["max_seq"],
            "architecture": "SwiGLU + GQA(1/2) + tied-embedding + label_smoothing + z_loss",
            "kv_bytes_per_token": kv_bytes,
        }

    # -------------------------------------------------------------- 前向
    def forward(self, ids: np.ndarray, *, cache=None, start_pos: int = 0,
                tape: Optional[list] = None, training: bool = False) -> np.ndarray:
        c, P = self.cfg, self.params
        B, T = ids.shape
        H, Hkv, Dh = c["n_heads"], c["n_kv_heads"], c["head_dim"]
        x = P["emb"][ids]
        if training and DROPOUT > 0:
            dm0 = (self.rng.random(x.shape) >= DROPOUT).astype(np.float32) / (1.0 - DROPOUT)
            x = x * dm0
        else:
            dm0 = None
        for li in range(c["n_layers"]):
            pre = f"L{li}."
            h, ln1 = _rmsnorm(x, P[pre + "ln1"])
            q = (h @ P[pre + "Wq"]).reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
            k = (h @ P[pre + "Wk"]).reshape(B, T, Hkv, Dh).transpose(0, 2, 1, 3)
            v = (h @ P[pre + "Wv"]).reshape(B, T, Hkv, Dh).transpose(0, 2, 1, 3)
            q = _rope_apply(q, self.cos, self.sin, start_pos)
            k = _rope_apply(k, self.cos, self.sin, start_pos)
            if cache is not None:
                K, Vc = cache[li]
                K[:, :, start_pos:start_pos + T] = k
                Vc[:, :, start_pos:start_pos + T] = v
                k_all, v_all = K[:, :, : start_pos + T], Vc[:, :, : start_pos + T]
            else:
                k_all, v_all = k, v
            rep = H // Hkv
            k_rep = np.repeat(k_all, rep, axis=1)
            v_rep = np.repeat(v_all, rep, axis=1)
            scale = 1.0 / math.sqrt(Dh)
            scores = np.einsum("bhqd,bhkd->bhqk", q, k_rep) * scale
            L = scores.shape[-1]
            if T > 1:
                if L == T and start_pos == 0:
                    scores = scores + self.mask[:T, :T]
                else:
                    qi = np.arange(start_pos, start_pos + T)[:, None]
                    ki = np.arange(L)[None, :]
                    scores = np.where(ki <= qi, scores, -np.inf)
            p = _softmax(scores, axis=-1)
            o = np.einsum("bhqk,bhkd->bhqd", p, v_rep)
            o = o.transpose(0, 2, 1, 3).reshape(B, T, c["d_model"])
            y = o @ P[pre + "Wo"]
            if training and DROPOUT > 0:
                dm1 = (self.rng.random(y.shape) >= DROPOUT).astype(np.float32) / (1.0 - DROPOUT)
                y = y * dm1
            else:
                dm1 = None
            x = x + y
            h2, ln2 = _rmsnorm(x, P[pre + "ln2"])
            a = h2 @ P[pre + "W1"]
            g = h2 @ P[pre + "Wg"]
            act = _silu(a) * g
            mlp = act @ P[pre + "W2"]
            if training and DROPOUT > 0:
                dm2 = (self.rng.random(mlp.shape) >= DROPOUT).astype(np.float32) / (1.0 - DROPOUT)
                mlp = mlp * dm2
            else:
                dm2 = None
            x = x + mlp
            if tape is not None:
                tape.append({"pre": pre, "ln1": ln1, "h": h, "q": q,
                             "k": k, "v": v, "k_all": k_all, "v_all": v_all,
                             "p": p, "o": o, "ln2": ln2, "h2": h2,
                             "a": a, "g": g, "act": act, "dm1": dm1, "dm2": dm2})
        xf, lnf = _rmsnorm(x, P["ln_f"])
        logits = xf @ P["emb"].T
        if tape is not None:
            tape.append({"lnf": lnf, "xf": xf, "ids": ids, "dm0": dm0})
        return logits

    # -------------------------------------------------------------- 损失 + 反向
    def loss_and_grads(self, ids: np.ndarray, targets: np.ndarray, *, training: bool = True) -> tuple[float, dict]:
        c, P = self.cfg, self.params
        tape: list = []
        logits = self.forward(ids, tape=tape, training=training)
        B, T, V = logits.shape
        flat = logits.reshape(-1, V)
        tgt = targets.reshape(-1)
        n = tgt.shape[0]
        mx = flat.max(axis=1, keepdims=True)
        shifted = flat - mx
        lse = np.log(np.sum(np.exp(shifted), axis=1, keepdims=True))
        logp = shifted - lse
        rows = np.arange(n)
        nll = -logp[rows, tgt]
        smooth = -logp.mean(axis=1)
        loss_vec = (1.0 - LABEL_SMOOTHING) * nll + LABEL_SMOOTHING * smooth
        z_vec = Z_LOSS * (lse.reshape(-1) ** 2)
        loss = float(np.mean(loss_vec + z_vec))

        p = np.exp(logp)
        g = p.copy()
        g[rows, tgt] -= 1.0
        g = (1.0 - LABEL_SMOOTHING) * g + LABEL_SMOOTHING * (p - 1.0 / V)
        g = g + (2.0 * Z_LOSS * lse) * p
        g /= n
        dlogits = g.reshape(B, T, V)

        grads: dict = {}
        tail = tape[-1]
        xf, lnf = tail["xf"], tail["lnf"]
        # 权重共享：输出投影用 emb，梯度要分两路汇到 emb
        grads["emb"] = np.einsum("btv,btd->vd", dlogits, xf)
        dxf = dlogits @ P["emb"]
        dx, grads["ln_f"] = _rmsnorm_grad(dxf, lnf)
        H, Hkv, Dh = c["n_heads"], c["n_kv_heads"], c["head_dim"]
        for li in range(c["n_layers"] - 1, -1, -1):
            t = tape[li]
            pre = t["pre"]
            # --- MLP（SwiGLU）
            dmlp = dx * (t["dm2"] if t["dm2"] is not None else 1.0)
            grads[pre + "W2"] = np.einsum("btf,btd->fd", t["act"], dmlp)
            dact = dmlp @ P[pre + "W2"].T
            da = dact * _silu_grad(t["a"]) * t["g"]
            dg_ = dact * _silu(t["a"])
            grads[pre + "Wg"] = np.einsum("btd,btf->df", t["h2"], dg_)
            grads[pre + "W1"] = np.einsum("btd,btf->df", t["h2"], da)
            dh2 = da @ P[pre + "W1"].T + dg_ @ P[pre + "Wg"].T
            dx_mid, grads[pre + "ln2"] = _rmsnorm_grad(dh2, t["ln2"])
            dx = dx + dx_mid
            # --- 注意力（GQA）
            dy = dx * (t["dm1"] if t["dm1"] is not None else 1.0)
            grads[pre + "Wo"] = np.einsum("btd,bte->de", t["o"], dy)
            do = (dy @ P[pre + "Wo"].T).reshape(B, T, H, Dh).transpose(0, 2, 1, 3)
            p_, v_rep = t["p"], t["v_all"]
            dp = np.einsum("bhqd,bhkd->bhqk", do, np.repeat(v_rep, H // Hkv, axis=1))
            dv_rep = np.einsum("bhqk,bhqd->bhkd", p_, do)
            ds = p_ * (dp - np.sum(dp * p_, axis=-1, keepdims=True))
            ds = ds * (1.0 / math.sqrt(Dh))
            dq = np.einsum("bhqk,bhkd->bhqd", ds, np.repeat(t["k_all"], H // Hkv, axis=1))
            dk_rep = np.einsum("bhqk,bhqd->bhkd", ds, t["q"])
            if H != Hkv:
                shp = dk_rep.shape
                dk_rep = dk_rep.reshape(shp[0], Hkv, H // Hkv, shp[2], shp[3]).sum(axis=2)
                dv_rep = dv_rep.reshape(shp[0], Hkv, H // Hkv, shp[2], shp[3]).sum(axis=2)
            dk_all, dv_all = dk_rep[:, :, :T], dv_rep[:, :, :T]
            dq = _rope_apply_grad(dq, self.cos, self.sin, 0)
            dk_all = _rope_apply_grad(dk_all, self.cos, self.sin, 0)
            dq2 = dq.transpose(0, 2, 1, 3).reshape(B, T, c["d_model"])
            dk2 = dk_all.transpose(0, 2, 1, 3).reshape(B, T, Hkv * Dh)
            dv2 = dv_all.transpose(0, 2, 1, 3).reshape(B, T, Hkv * Dh)
            grads[pre + "Wq"] = np.einsum("btd,bte->de", t["h"], dq2)
            grads[pre + "Wk"] = np.einsum("btd,bte->de", t["h"], dk2)
            grads[pre + "Wv"] = np.einsum("btd,bte->de", t["h"], dv2)
            dh = dq2 @ P[pre + "Wq"].T + dk2 @ P[pre + "Wk"].T + dv2 @ P[pre + "Wv"].T
            dx_ln1, grads[pre + "ln1"] = _rmsnorm_grad(dh, t["ln1"])
            dx = dx + dx_ln1
        # --- 词嵌入（另一路梯度来自输出投影，上面已给）
        ids_flat = tail["ids"].reshape(-1)
        if tail["dm0"] is not None:
            dx = dx * tail["dm0"]
        demb = np.zeros_like(P["emb"])
        np.add.at(demb, ids_flat, dx.reshape(-1, c["d_model"]))
        grads["emb"] = grads["emb"] + demb
        return loss, grads

    # -------------------------------------------------------------- 落盘
    def save(self, path, *, extra_meta: Optional[dict] = None) -> str:
        import json
        from pathlib import Path
        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(p / "model_v2.npz", **self.params)
        meta = {"arch": "arch_v2", "cfg": self.cfg, "params": self.n_params,
                "architecture": self.summary()["architecture"],
                "hardwired": {"gqa_group": GQA_GROUP, "label_smoothing": LABEL_SMOOTHING,
                              "z_loss": Z_LOSS, "dropout": DROPOUT}}
        meta.update(extra_meta or {})
        (p / "arch_v2.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(p)

    @classmethod
    def load(cls, path, *, dtype=np.float32) -> "ArchLM":
        from pathlib import Path
        p = Path(path)
        f = p / "model_v2.npz" if (p / "model_v2.npz").exists() else p
        with np.load(f) as z:
            params = {k: z[k].astype(dtype) for k in z.files}
        cfg = {}
        meta_f = p / "arch_v2.json"
        if meta_f.exists():
            import json
            cfg = json.loads(meta_f.read_text(encoding="utf-8")).get("cfg", {})
        return cls(cfg, params=params)

    # -------------------------------------------------------------- 推理
    def new_cache(self, batch: int = 1) -> list:
        c = self.cfg
        Hkv, Dh = c["n_kv_heads"], c["head_dim"]
        return [[np.zeros((batch, Hkv, c["max_seq"], Dh), dtype=np.float32),
                 np.zeros((batch, Hkv, c["max_seq"], Dh), dtype=np.float32)]
                for _ in range(c["n_layers"])]

    def generate(self, prompt_ids, *, max_new_tokens: int = 32, temperature: float = 0.0,
                 top_k: int = 0, seed: int = 0) -> list[int]:
        ids = [int(i) for i in prompt_ids]
        cache = self.new_cache(1)
        rng = np.random.default_rng(seed)
        logits = self.forward(np.array([ids], dtype=np.int64), cache=cache, start_pos=0)
        pos = len(ids)
        out: list[int] = []
        for _ in range(max_new_tokens):
            cur = logits[0, -1].copy()
            if temperature <= 0:
                nxt = int(np.argmax(cur))
            else:
                z = cur / max(1e-6, temperature)
                if top_k:
                    keep = np.argsort(-z)[:top_k]
                    m = np.full_like(z, -np.inf)
                    m[keep] = z[keep]
                    z = m
                z = z - z.max()
                pr = np.exp(z) / np.sum(np.exp(z))
                nxt = int(rng.choice(len(pr), p=pr))
            out.append(nxt)
            ids.append(nxt)
            if pos >= self.cfg["max_seq"]:
                break
            logits = self.forward(np.array([[nxt]], dtype=np.int64), cache=cache, start_pos=pos)
            pos += 1
        return out


class AdamW2:
    """AdamW（解耦权重衰减），与主核同族但独立实现。"""

    def __init__(self, params: dict, *, lr: float = 3e-3, betas=(0.9, 0.95), eps: float = 1e-8,
                 weight_decay: float = 0.01):
        self.lr, self.b1, self.b2, self.eps, self.wd = lr, betas[0], betas[1], eps, weight_decay
        self.m = {k: np.zeros_like(v) for k, v in params.items()}
        self.v = {k: np.zeros_like(v) for k, v in params.items()}
        self.t = 0

    def step(self, params: dict, grads: dict, lr: Optional[float] = None) -> None:
        self.t += 1
        lr = self.lr if lr is None else lr
        for k, p in params.items():
            g = grads.get(k)
            if g is None:
                continue
            m = self.b1 * self.m[k] + (1 - self.b1) * g
            v = self.b2 * self.v[k] + (1 - self.b2) * (g * g)
            self.m[k], self.v[k] = m, v
            mh = m / (1 - self.b1 ** self.t)
            vh = v / (1 - self.b2 ** self.t)
            if self.wd > 0 and p.ndim > 1:
                p -= lr * self.wd * p
            p -= lr * mh / (np.sqrt(vh) + self.eps)


def lr_at(step: int, total: int, base: float, warmup: int = 20, min_ratio: float = 0.1) -> float:
    if step < warmup:
        return base * (step + 1) / max(1, warmup)
    prog = (step - warmup) / max(1, total - warmup)
    cos = 0.5 * (1.0 + math.cos(math.pi * min(1.0, prog)))
    return base * (min_ratio + (1 - min_ratio) * cos)


def clip_grads(grads: dict, max_norm: float) -> float:
    total = math.sqrt(sum(float(np.sum(g * g)) for g in grads.values()))
    if max_norm > 0 and total > max_norm:
        s = max_norm / (total + 1e-12)
        for k in grads:
            grads[k] = grads[k] * s
    return total