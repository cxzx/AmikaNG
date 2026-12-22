# -*- coding: utf-8 -*-
"""P1 自研模型结构（PyTorch 仅作基础设施，许可 Apache-2.0；结构原创 clean-room）。

decoder-only Transformer：learned pos emb + pre-LN 因果自注意力 + GELU FFN。
配置驱动，与本机 NumPy 核同族（扩 vocab/seq/depth 后的 P1 档）。
"""
from __future__ import annotations

import math
import torch
import torch.nn as nn
import torch.nn.functional as F

DEFAULT_CONFIG = {
    "vocab": 32000, "d_model": 512, "n_layers": 8, "n_heads": 8,
    "d_ff": 2048, "max_seq": 1024, "dropout": 0.0,
}


class Block(nn.Module):
    def __init__(self, c):
        super().__init__()
        self.ln1 = nn.LayerNorm(c["d_model"])
        self.qkv = nn.Linear(c["d_model"], 3 * c["d_model"], bias=False)
        self.proj = nn.Linear(c["d_model"], c["d_model"], bias=False)
        self.ln2 = nn.LayerNorm(c["d_model"])
        self.ff1 = nn.Linear(c["d_model"], c["d_ff"])
        self.ff2 = nn.Linear(c["d_ff"], c["d_model"])
        self.n_heads = c["n_heads"]

    def forward(self, x):
        b, t, d = x.shape
        h = self.ln1(x)
        q, k, v = self.qkv(h).chunk(3, dim=-1)
        q = q.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        k = k.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        v = v.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        a = F.scaled_dot_product_attention(q, k, v, is_causal=True)
        x = x + self.proj(a.transpose(1, 2).reshape(b, t, d))
        h = self.ln2(x)
        x = x + self.ff2(F.gelu(self.ff1(h)))
        return x


class P1Model(nn.Module):
    def __init__(self, config=None):
        super().__init__()
        c = dict(DEFAULT_CONFIG)
        c.update(config or {})
        self.config = c
        self.emb = nn.Embedding(c["vocab"], c["d_model"])
        self.pos = nn.Embedding(c["max_seq"], c["d_model"])
        self.blocks = nn.ModuleList([Block(c) for _ in range(c["n_layers"])])
        self.ln_f = nn.LayerNorm(c["d_model"])
        self.head = nn.Linear(c["d_model"], c["vocab"], bias=False)

    def forward(self, ids, targets=None):
        b, t = ids.shape
        x = self.emb(ids) + self.pos(torch.arange(t, device=ids.device))[None, :, :]
        for blk in self.blocks:
            x = blk(x)
        logits = self.head(self.ln_f(x))
        loss = None
        if targets is not None:
            loss = F.cross_entropy(logits[:, :-1].reshape(-1, logits.size(-1)),
                                   targets[:, 1:].reshape(-1))
        return logits, loss

    @torch.no_grad()
    def generate(self, ids, max_new=24, temperature=0.0):
        for _ in range(max_new):
            logits, _ = self(ids[:, -self.config["max_seq"]:])
            nxt = logits[:, -1]
            if temperature <= 0:
                tok = nxt.argmax(-1, keepdim=True)
            else:
                tok = torch.multinomial(F.softmax(nxt / temperature, -1), 1)
            ids = torch.cat([ids, tok], dim=1)
        return ids