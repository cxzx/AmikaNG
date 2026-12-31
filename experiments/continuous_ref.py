# -*- coding: utf-8 -*-
"""自研连续参考骨干（仅用于自研 LIF 模型的蒸馏教师，不参与线上推理）。"""
from __future__ import annotations
import json
import torch
import torch.nn as nn
import torch.nn.functional as F


class ContinuousBlock(nn.Module):
    def __init__(self, d, ff, heads, eps=1e-5):
        super().__init__()
        self.d, self.h, self.dh, self.kv, self.eps = d, heads, d // heads, heads // 2, eps
        self.ln1 = nn.RMSNorm(d, eps=eps)
        self.ln2 = nn.RMSNorm(d, eps=eps)
        self.wq = nn.Linear(d, d, bias=False)
        self.wk = nn.Linear(d, self.kv * self.dh, bias=False)
        self.wv = nn.Linear(d, self.kv * self.dh, bias=False)
        self.wo = nn.Linear(d, d, bias=False)
        self.w1 = nn.Linear(d, ff, bias=False)
        self.wg = nn.Linear(d, ff, bias=False)
        self.w2 = nn.Linear(ff, d, bias=False)

    def _rope(self, x, cos, sin):
        h = x.shape[-1] // 2
        x1, x2 = x[..., :h], x[..., h:]
        return torch.cat([x1 * cos - x2 * sin, x1 * sin + x2 * cos], dim=-1)

    def forward(self, x, cos, sin):
        B, T, D = x.shape
        H, Dh, kv = self.h, self.dh, self.kv
        h = self.ln1(x)
        q = self.wq(h).view(B, T, H, Dh).transpose(1, 2)
        k = self.wk(h).view(B, T, kv, Dh).transpose(1, 2)
        v = self.wv(h).view(B, T, kv, Dh).transpose(1, 2)
        q = self._rope(q, cos, sin)
        k = self._rope(k, cos, sin)
        rep = H // kv
        k = k.repeat_interleave(rep, dim=1)
        v = v.repeat_interleave(rep, dim=1)
        y = F.scaled_dot_product_attention(q, k, v, is_causal=True, dropout_p=0.0)
        y = y.transpose(1, 2).reshape(B, T, D)
        x = x + self.wo(y)
        h2 = self.ln2(x)
        x = x + self.w2(F.silu(self.w1(h2)) * self.wg(h2))
        return x


class ContinuousLM(nn.Module):
    def __init__(self, V=860, d=384, L=6, ff=1024, heads=8, max_seq=320,
                 rope_base=10000.0, rope_factor=1.0):
        super().__init__()
        self.cfg = dict(vocab_size=V, d_model=d, n_layers=L, n_heads=heads,
                        d_ff=ff, max_seq=max_seq, rope_base=rope_base,
                        rope_factor=float(rope_factor), eps=1e-5)
        self.wte = nn.Embedding(V, d)
        self.blocks = nn.ModuleList([ContinuousBlock(d, ff, heads) for _ in range(L)])
        self.lnf = nn.RMSNorm(d, eps=1e-5)

    def _rope_tables(self, T, device):
        Dh = self.cfg["d_model"] // self.cfg["n_heads"]
        half = Dh // 2
        inv = 1.0 / (self.cfg["rope_base"] ** (
            torch.arange(0, half, device=device, dtype=torch.float32) * 2.0 / Dh))
        pos = (torch.arange(T, device=device, dtype=torch.float32)
               / max(1e-6, float(self.cfg.get("rope_factor", 1.0))))[:, None]
        ang = pos * inv[None, :]
        return ang.cos()[None, None], ang.sin()[None, None]

    def forward(self, ids):
        cos, sin = self._rope_tables(ids.shape[1], ids.device)
        x = self.wte(ids)
        for b in self.blocks:
            x = b(x, cos, sin)
        return self.lnf(x) @ self.wte.weight.t()

    @classmethod
    def from_npz(cls, path):
        z = np_load(path)
        cfg = {}
        if "__meta__" in z.files:
            try:
                cfg = json.loads(str(z["__meta__"].item()))
            except Exception:
                cfg = {}
        kw = {}
        for mk, ak in (("vocab_size", "V"), ("d_model", "d"), ("n_layers", "L"),
                       ("d_ff", "ff"), ("n_heads", "heads"), ("max_seq", "max_seq"),
                       ("rope_base", "rope_base"), ("rope_factor", "rope_factor")):
            if mk in cfg:
                kw[ak] = cfg[mk]
        model = cls(**kw)
        model.wte.weight.data.copy_(torch.from_numpy(z["wte"]))
        for i, b in enumerate(model.blocks):
            b.ln1.weight.data.copy_(torch.from_numpy(z[f"l{i}.ln1"]))
            b.wq.weight.data.copy_(torch.from_numpy(z[f"l{i}.wq"].T))
            b.wk.weight.data.copy_(torch.from_numpy(z[f"l{i}.wk"].T))
            b.wv.weight.data.copy_(torch.from_numpy(z[f"l{i}.wv"].T))
            b.wo.weight.data.copy_(torch.from_numpy(z[f"l{i}.wo"].T))
            b.ln2.weight.data.copy_(torch.from_numpy(z[f"l{i}.ln2"]))
            b.w1.weight.data.copy_(torch.from_numpy(z[f"l{i}.w1"].T))
            b.wg.weight.data.copy_(torch.from_numpy(z[f"l{i}.wg"].T))
            b.w2.weight.data.copy_(torch.from_numpy(z[f"l{i}.w2"].T))
        model.lnf.weight.data.copy_(torch.from_numpy(z["ln_f"]))
        return model


def np_load(path):
    import numpy as np
    return np.load(str(path), allow_pickle=False)
