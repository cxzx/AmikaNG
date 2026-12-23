"""P1 自研 Transformer 的纯 NumPy 推理内核（东方青龙·龙女 P1 权重）。

仅加载 P1 kit 产出的 ``best.npz`` / ``model.npz`` 权重（PyTorch state_dict 键），
用 NumPy 复现 decoder-only 前向：learned pos embedding + pre-LN 因果自注意力 +
GELU FFN + 独立 lm head。用于本机 deploy / gateway 直接加载云端训练的 P1 权重，
不依赖 PyTorch。clean-room 实现，不复制任何第三方模型代码。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

DEFAULT_P1_CONFIG = {
    "vocab": 32000, "d_model": 512, "n_layers": 8, "n_heads": 8,
    "d_ff": 2048, "max_seq": 1024, "dropout": 0.0,
}
_ERF = np.frompyfunc(math.erf, 1, 1)


def _gelu(x: np.ndarray) -> np.ndarray:
    return (0.5 * x * (1.0 + _ERF(x / math.sqrt(2.0)).astype(x.dtype))).astype(x.dtype)


def _layernorm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    return ((x - mean) / np.sqrt(var + eps) * weight + bias).astype(x.dtype)


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    m = np.max(x, axis=axis, keepdims=True)
    e = np.exp(x - m)
    return (e / np.sum(e, axis=axis, keepdims=True)).astype(np.float32)


def _load_sidecar_meta(path: Path) -> dict:
    for cand in (path.with_suffix(".meta.json"), path.parent / "best.meta.json", path.parent / "meta.json"):
        if cand.is_file():
            try:
                doc = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(doc, dict):
                    return doc
            except Exception:
                pass
    return {}


class P1RuntimeLM:
    """加载 P1 state_dict npz 的纯 NumPy 推理模型。"""

    def __init__(self, config: Optional[dict] = None, params: Optional[dict] = None,
                 *, meta: Optional[dict] = None, dtype=np.float32):
        cfg = dict(DEFAULT_P1_CONFIG)
        source = {}
        if isinstance(config, dict):
            source.update(config.get("config") if isinstance(config.get("config"), dict) else config)
        for k in DEFAULT_P1_CONFIG:
            if k in source:
                cfg[k] = int(source[k]) if k not in ("dropout",) else float(source[k])
        self.cfg = cfg
        self.vocab_size = int(cfg["vocab"])
        self.d_model = int(cfg["d_model"])
        self.n_layers = int(cfg["n_layers"])
        self.n_heads = int(cfg["n_heads"])
        self.d_ff = int(cfg["d_ff"])
        self.max_seq = int(cfg["max_seq"])
        self.head_dim = self.d_model // self.n_heads
        if self.head_dim * self.n_heads != self.d_model:
            raise ValueError("d_model 必须能被 n_heads 整除")
        self.dtype = np.dtype(dtype)
        self.meta = dict(meta or {})
        self.params: dict[str, np.ndarray] = {}
        if params is not None:
            self.params = {k: np.asarray(v, dtype=self.dtype) for k, v in params.items()}
        self.tokenizer_vocab_size: Optional[int] = None
        self._validate_params()

    def _validate_params(self) -> None:
        required = ["emb.weight", "pos.weight", "ln_f.weight", "ln_f.bias", "head.weight"]
        for i in range(self.n_layers):
            required += [f"blocks.{i}.ln1.weight", f"blocks.{i}.ln1.bias", f"blocks.{i}.qkv.weight",
                         f"blocks.{i}.proj.weight", f"blocks.{i}.ln2.weight", f"blocks.{i}.ln2.bias",
                         f"blocks.{i}.ff1.weight", f"blocks.{i}.ff1.bias", f"blocks.{i}.ff2.weight",
                         f"blocks.{i}.ff2.bias"]
        missing = [k for k in required if k not in self.params]
        if missing:
            raise ValueError(f"P1 权重缺少参数: {missing[:6]}")
        if self.params["emb.weight"].shape[0] < self.vocab_size:
            self.vocab_size = int(self.params["emb.weight"].shape[0])
            self.cfg["vocab"] = self.vocab_size
        self.model_vocab_size = int(self.params["emb.weight"].shape[0]) if self.params else int(self.vocab_size)

    def attach_tokenizer_vocab(self, vocab_size: int) -> int:
        """统一 tokenizer 词表口径：tokenizer id 必须落在模型嵌入行数内。

        权重词表可以大于 tokenizer（尾部是未使用/预留行）；但 tokenizer 不能大于
        模型词表，否则生成 id 会越界。返回有效词表大小。
        """
        v = int(vocab_size)
        if v < 1:
            raise ValueError("tokenizer vocab_size 必须为正整数")
        if v > self.vocab_size:
            raise ValueError(f"tokenizer 词表 {v} 超过模型词表 {self.vocab_size}")
        self.tokenizer_vocab_size = v
        self.cfg["tokenizer_vocab"] = v
        return v

    @classmethod
    def load(cls, path: str | Path, *, dtype=np.float32) -> "P1RuntimeLM":
        p = Path(path)
        with np.load(str(p), allow_pickle=False) as z:
            params = {k: np.asarray(z[k], dtype=dtype) for k in z.files if k != "__meta__"}
            meta = {}
            if "__meta__" in z.files:
                try:
                    raw = str(z["__meta__"].item())
                    meta = json.loads(raw) if raw else {}
                except Exception:
                    meta = {}
        if not meta:
            meta = _load_sidecar_meta(p)
        if not meta:
            # 从权重形状推断最小配置，避免仅凭 sidecar 缺失就拒绝加载
            if "emb.weight" in params:
                vocab, d_model = params["emb.weight"].shape
                n_layers = sum(1 for k in params if k.endswith(".ln1.weight") and k.startswith("blocks."))
                n_heads = max(1, d_model // 64) if d_model % 64 == 0 else 8
                meta = {"config": {"vocab": int(vocab), "d_model": int(d_model),
                                   "n_layers": int(n_layers), "n_heads": int(n_heads),
                                   "d_ff": int(params.get("blocks.0.ff1.weight", np.zeros((d_model * 4, d_model))).shape[0]),
                                   "max_seq": int(params.get("pos.weight", np.zeros((1024, d_model))).shape[0])}}
        return cls(meta, params, meta=meta, dtype=dtype)

    def summary(self) -> dict:
        tok_vocab = self.tokenizer_vocab_size
        eff = min(self.vocab_size, tok_vocab) if tok_vocab else self.vocab_size
        return {"arch": "p1", "vocab_size": self.vocab_size,
                "model_vocab_size": self.model_vocab_size,
                "tokenizer_vocab_size": tok_vocab,
                "effective_vocab_size": eff,
                "vocab_unified": bool(tok_vocab is None or tok_vocab <= self.vocab_size),
                "d_model": self.d_model, "n_layers": self.n_layers, "n_heads": self.n_heads,
                "d_ff": self.d_ff, "max_seq": self.max_seq,
                "params": int(sum(v.size for v in self.params.values())),
                "meta": dict(self.meta)}

    def forward(self, ids: np.ndarray, *, return_hidden: bool = False) -> np.ndarray:
        ids = np.asarray(ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        if ids.ndim != 2:
            raise ValueError("ids 形状应为 (B,T)")
        if ids.size and (int(ids.min()) < 0 or int(ids.max()) >= self.vocab_size):
            raise ValueError(f"token id 超出模型词表范围 [0,{self.vocab_size})")
        if ids.shape[1] > self.max_seq:
            ids = ids[:, -self.max_seq:]
        b, t = ids.shape
        p = self.params
        x = p["emb.weight"][ids] + p["pos.weight"][:t][None, :, :]
        scale = 1.0 / math.sqrt(self.head_dim)
        causal = np.triu(np.ones((t, t), dtype=bool), k=1)
        for i in range(self.n_layers):
            pre = f"blocks.{i}."
            h = _layernorm(x, p[pre + "ln1.weight"], p[pre + "ln1.bias"])
            qkv = h @ p[pre + "qkv.weight"].T
            q, k, v = np.split(qkv, 3, axis=-1)
            q = q.reshape(b, t, self.n_heads, self.head_dim).transpose(0, 2, 1, 3)
            k = k.reshape(b, t, self.n_heads, self.head_dim).transpose(0, 2, 1, 3)
            v = v.reshape(b, t, self.n_heads, self.head_dim).transpose(0, 2, 1, 3)
            scores = (q @ k.transpose(0, 1, 3, 2)) * scale
            scores = scores.masked_fill(causal[None, None, :, :], -1e9) if hasattr(scores, "masked_fill") else np.where(causal[None, None, :, :], -1e9, scores)
            attn = _softmax(scores, axis=-1)
            out = attn @ v
            out = out.transpose(0, 2, 1, 3).reshape(b, t, self.d_model)
            out = out @ p[pre + "proj.weight"].T
            x = x + out
            h2 = _layernorm(x, p[pre + "ln2.weight"], p[pre + "ln2.bias"])
            ff = _gelu(h2 @ p[pre + "ff1.weight"].T + p[pre + "ff1.bias"])
            ff = ff @ p[pre + "ff2.weight"].T + p[pre + "ff2.bias"]
            x = x + ff
        h = _layernorm(x, p["ln_f.weight"], p["ln_f.bias"])
        if return_hidden:
            return h
        return h @ p["head.weight"].T

    def generate(self, prompt_ids, *, max_new_tokens: int = 12, temperature: float = 0.0,
                 top_k: Optional[int] = None, seed: Optional[int] = None,
                 stop_ids: Iterable[int] = (1,)) -> dict:
        ids = np.asarray(prompt_ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        if ids.ndim != 2 or ids.shape[0] != 1:
            raise ValueError("generate 仅支持单条 (T,) 或 (1,T) prompt")
        if ids.shape[1] == 0:
            raise ValueError("prompt 不能为空")
        stop = set(int(x) for x in (stop_ids or ()))
        rng = np.random.default_rng(seed)
        new_ids: list[int] = []
        logprobs: list[float] = []
        finish = "length"
        for _ in range(max(0, int(max_new_tokens))):
            window = ids[:, -self.max_seq:]
            logits = self.forward(window)[0, -1].astype(np.float64)
            if temperature is None or float(temperature) <= 0:
                nxt = int(np.argmax(logits))
                lp = float(logits[nxt] - np.max(logits) - math.log(np.sum(np.exp(logits - np.max(logits)))))
            else:
                scaled = logits / max(1e-6, float(temperature))
                if top_k and int(top_k) > 0 and int(top_k) < scaled.size:
                    keep = np.argpartition(scaled, -int(top_k))[-int(top_k):]
                    mask = np.full(scaled.size, -np.inf)
                    mask[keep] = scaled[keep]
                    scaled = mask
                m = np.max(scaled)
                probs = np.exp(scaled - m)
                probs = probs / np.sum(probs)
                nxt = int(rng.choice(probs.size, p=probs))
                lp = float(math.log(max(float(probs[nxt]), 1e-12)))
            ids = np.concatenate([ids, np.array([[nxt]], dtype=np.int64)], axis=1)
            new_ids.append(nxt)
            logprobs.append(lp)
            if nxt in stop:
                finish = "stop"
                break
        return {"ids": ids, "new_ids": new_ids, "logprobs": logprobs,
                "mean_logprob": float(np.mean(logprobs)) if logprobs else 0.0,
                "completion_tokens": len(new_ids), "finish": finish}


__all__ = ["P1RuntimeLM", "DEFAULT_P1_CONFIG"]
