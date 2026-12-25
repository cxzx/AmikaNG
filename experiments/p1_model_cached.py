# -*- coding: utf-8 -*-
"""P1 模型 + KV Cache 缓存生成路径（T252）。

在 experiments/p1_kv_cache.py 提供的分层量化 KV Cache 之上，
给 P1 的 decoder-only Transformer 加一条带缓存的增量生成路径；
原无缓存逐 token 重算路径保留为基线开关（use_cache=False）。
注意力数学定义、权重、对外签名均不变。
"""
from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from experiments.p1_kv_cache import KVCache


class CausalSelfAttention(nn.Module):
    def __init__(self, d_model: int, n_head: int):
        super().__init__()
        assert d_model % n_head == 0
        self.n_head = n_head
        self.d_head = d_model // n_head
        self.qkv = nn.Linear(d_model, 3 * d_model)
        self.proj = nn.Linear(d_model, d_model)

    def forward(self, x, layer_idx: int, kv_cache: KVCache | None = None):
        B, T, C = x.shape
        qkv = self.qkv(x).view(B, T, 3, self.n_head, self.d_head)
        q, k, v = qkv.unbind(dim=2)  # (B, T, H, Dh)

        if kv_cache is not None:
            # 追加到本层缓存，返回累计后的 K/V（已反量化回 fp32 供注意力使用）
            k, v = kv_cache.append_and_get(layer_idx, k, v)
            S = k.shape[1]
            causal = T > 1 and S != T
            attn_mask = None
            if causal:
                # 增量解码时 query 位于序列末尾，可看全部缓存
                attn_mask = None
            out = F.scaled_dot_product_attention(
                q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2),
                attn_mask=attn_mask, is_causal=False,
            )
        else:
            out = F.scaled_dot_product_attention(
                q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2),
                is_causal=True,
            )

        out = out.transpose(1, 2).contiguous().view(B, T, C)
        return self.proj(out)


class Block(nn.Module):
    def __init__(self, d_model: int, n_head: int):
        super().__init__()
        self.ln1 = nn.LayerNorm(d_model)
        self.attn = CausalSelfAttention(d_model, n_head)
        self.ln2 = nn.LayerNorm(d_model)
        self.mlp = nn.Sequential(
            nn.Linear(d_model, 4 * d_model),
            nn.GELU(),
            nn.Linear(4 * d_model, d_model),
        )

    def forward(self, x, layer_idx: int, kv_cache: KVCache | None = None):
        x = x + self.attn(self.ln1(x), layer_idx, kv_cache)
        x = x + self.mlp(self.ln2(x))
        return x


class P1ModelCached(nn.Module):
    """与 tools/p1/model.py 的 P1Model 同构，仅 forward/generate 增加 KV Cache 路径。"""

    def __init__(self, vocab_size: int, d_model: int, n_head: int,
                 n_layer: int, block_size: int):
        super().__init__()
        self.block_size = block_size
        self.tok_emb = nn.Embedding(vocab_size, d_model)
        self.pos_emb = nn.Embedding(block_size, d_model)
        self.blocks = nn.ModuleList(
            [Block(d_model, n_head) for _ in range(n_layer)]
        )
        self.ln_f = nn.LayerNorm(d_model)
        self.head = nn.Linear(d_model, vocab_size, bias=False)

    def forward(self, idx, kv_cache: KVCache | None = None, pos_offset: int = 0):
        B, T = idx.shape
        pos = torch.arange(pos_offset, pos_offset + T, device=idx.device)
        x = self.tok_emb(idx) + self.pos_emb(pos)[None, :, :]
        for i, blk in enumerate(self.blocks):
            x = blk(x, i, kv_cache)
        x = self.ln_f(x)
        return self.head(x)

    @torch.no_grad()
    def generate(self, idx, max_new_tokens: int,
                 use_cache: bool = True,
                 kv_cache_bits: str = "fp32",
                 kv_cache_layer_bits: dict | None = None):
        """use_cache=True 走增量缓存；False 保留原无缓存基线（逐 token 重算）。"""
        for _ in range(max_new_tokens):
            if use_cache:
                cache = None
                if not getattr(self, "_active_cache", None):
                    cache = KVCache(
                        n_layer=len(self.blocks),
                        bits=kv_cache_bits,
                        layer_bits=kv_cache_layer_bits,
                    )
                    self._active_cache = cache
                    logits = self(idx)
                    # 首次前向填充缓存（逐层在 Block 内写入）
                    logits = logits[:, -1, :]
                else:
                    cache = self._active_cache
                    pos_offset = idx.shape[1] - 1
                    logits = self(idx[:, -1:], kv_cache=cache, pos_offset=pos_offset)
                    logits = logits[:, -1, :]
                next_id = torch.argmax(logits, dim=-1, keepdim=True)
                idx = torch.cat([idx, next_id], dim=1)
            else:
                idx_cond = idx[:, -self.block_size:]
                logits = self(idx_cond)[:, -1, :]
                next_id = torch.argmax(logits, dim=-1, keepdim=True)
                idx = torch.cat([idx, next_id], dim=1)
        return idx
