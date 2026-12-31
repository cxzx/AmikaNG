# -*- coding: utf-8 -*-
"""青龙自研 LIF 脉冲神经元语言/多模态骨干（clean-room，仅使用自研实现）。

设计要点（均为自研内核，不引入任何第三方源码、模型权重或外部脉冲库）：
- 将输入、Q/K/V、注意力分数和 FFN 门控映射为多步 LIF 脉冲发放率；
- 去除 softmax 与 SiLU，注意力使用因果脉冲共激活与归一化脉冲权重；
- 通道级脉冲共激活与自补偿，以及可学习膜衰减/阈值标量；
- 参数主键与旧 `.npz` 兼容，`forward_embeds` 支持多模态前缀拼接。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np
import torch
import torch.nn as nn


class ThresholdRobustSurrogateSpike(torch.autograd.Function):
    """阈值尺度无关的替代梯度（TrSG 思想的自研实现）。

    前向仍输出二值脉冲；反向用相对膜电位 u = v / th - 1 的 sigmoid 代理导数，
    并直接把代理导数作为对 v 的梯度（不再乘 1/th），使梯度幅度不随阈值放大或消失。
    共享标量阈值的梯度按元素数取均值，避免层内所有神经元求和导致梯度爆炸。
    """

    @staticmethod
    def forward(ctx, v, th, scale: float):
        ctx.save_for_backward(v)
        th_val = th.detach().clamp_min(1e-4) if torch.is_tensor(th) else max(float(th), 1e-4)
        ctx.th = float(th_val.item()) if torch.is_tensor(th_val) else float(th_val)
        ctx.scale = float(scale)
        ctx.th_is_tensor = bool(torch.is_tensor(th))
        return (v >= th).float()

    @staticmethod
    def backward(ctx, grad_out):
        v, = ctx.saved_tensors
        u = v / ctx.th - 1.0
        sg = torch.sigmoid(ctx.scale * u)
        grad_v = grad_out * sg * ctx.scale
        grad_th = None
        if ctx.th_is_tensor:
            grad_th = (-grad_out * sg * ctx.scale).mean()
        return grad_v, grad_th, None


class SurrogateSpike(torch.autograd.Function):
    """阶跃脉冲前向 + sigmoid 替代梯度反向；阈值支持可学习标量。"""

    @staticmethod
    def forward(ctx, v, th, scale: float):
        ctx.save_for_backward(v)
        ctx.th = float(th.detach().item()) if torch.is_tensor(th) else float(th)
        ctx.scale = float(scale)
        ctx.th_is_tensor = bool(torch.is_tensor(th))
        return (v >= th).float()

    @staticmethod
    def backward(ctx, grad_out):
        v, = ctx.saved_tensors
        sg = torch.sigmoid(ctx.scale * (v - ctx.th))
        grad_v = grad_out * sg * ctx.scale
        grad_th = None
        if ctx.th_is_tensor:
            grad_th = (-grad_out * sg * ctx.scale).sum()
        return grad_v, grad_th, None


class AtanSurrogateSpike(torch.autograd.Function):
    """ATan 替代梯度（自研 clean-room 实现）。

    前向输出硬脉冲；反向用相对膜电位 a=(v-th)/th 的 ATan 核
    sg = 1 / (1 + (kappa * a)^2)。相对尺度使替代梯度不随阈值尺度漂移，
    宽尾（kappa 越小越宽）缓解窄 surrogate 导致的梯度消失。
    """

    @staticmethod
    def forward(ctx, v, th, kappa: float):
        ctx.save_for_backward(v)
        th_val = th.detach().clamp_min(1e-4) if torch.is_tensor(th) else max(float(th), 1e-4)
        ctx.th = float(th_val.item()) if torch.is_tensor(th_val) else float(th_val)
        ctx.kappa = float(kappa)
        ctx.th_is_tensor = bool(torch.is_tensor(th))
        return (v >= th).float()

    @staticmethod
    def backward(ctx, grad_out):
        v, = ctx.saved_tensors
        a = v / ctx.th - 1.0
        sg = 1.0 / (1.0 + (ctx.kappa * a) ** 2)
        grad_v = grad_out * sg
        grad_th = None
        if ctx.th_is_tensor:
            # 共享标量阈值：按元素数取均值并截断，避免求和放大。
            grad_th = (-grad_out * sg).mean()
        return grad_v, grad_th, None


class BoxcarSurrogateSpike(torch.autograd.Function):
    """矩形/箱车替代梯度（自研 clean-room 实现）。

    前向输出硬脉冲；反向在相对膜电位窗口 |(v-th)/th| <= width 内传梯度 1，
    窗口外为 0。窗口宽度相对阈值定义，阈值改变时梯度支撑范围随之缩放。
    """

    @staticmethod
    def forward(ctx, v, th, width: float):
        ctx.save_for_backward(v)
        th_val = th.detach().clamp_min(1e-4) if torch.is_tensor(th) else max(float(th), 1e-4)
        ctx.th = float(th_val.item()) if torch.is_tensor(th_val) else float(th_val)
        ctx.width = float(width)
        ctx.th_is_tensor = bool(torch.is_tensor(th))
        return (v >= th).float()

    @staticmethod
    def backward(ctx, grad_out):
        v, = ctx.saved_tensors
        a = v / ctx.th - 1.0
        mask = (a.abs() <= ctx.width).float()
        grad_v = grad_out * mask
        grad_th = None
        if ctx.th_is_tensor:
            grad_th = (-grad_out * mask * a).mean()
        return grad_v, grad_th, None


class LIFSpikeRate(nn.Module):
    """多步 LIF 神经元：返回内部时间步平均发放率（0~1）。

    v_t = decay * v_{t-1} + current; spike_t = 1[v_t >= threshold]; soft reset。
    learnable=True 时 decay/threshold 为自研可学习标量，否则为固定超参。
    surrogate 支持 sigmoid / trsg / atan / boxcar（默认 sigmoid，旧行为不变）；
    mp_init=True 时用训练期末步膜电位均值 EMA 作为下一批初始膜电位（MP-Init）。
    """

    _SURROGATES = ("sigmoid", "trsg", "atan", "boxcar")

    def __init__(self, steps: int = 4, decay: float = 0.8,
                 threshold: float = 0.15, scale: float = 1.0,
                 learnable: bool = False, trsg: bool = False,
                 surrogate: str = "sigmoid", surrogate_kappa: float = 1.0,
                 surrogate_width: float = 1.0, mp_init: bool = False,
                 mp_momentum: float = 0.9):
        super().__init__()
        if steps < 1:
            raise ValueError("steps 必须 >= 1")
        if not (0.0 < decay < 1.0):
            raise ValueError("decay 必须在 (0,1)")
        if threshold <= 0:
            raise ValueError("threshold 必须 > 0")
        mode = str(surrogate or "sigmoid").lower()
        if trsg:
            mode = "trsg"
        if mode not in self._SURROGATES:
            raise ValueError(f"未知 surrogate: {surrogate!r}")
        if float(surrogate_kappa) <= 0:
            raise ValueError("surrogate_kappa 必须 > 0")
        if float(surrogate_width) <= 0:
            raise ValueError("surrogate_width 必须 > 0")
        if not (0.0 <= float(mp_momentum) < 1.0):
            raise ValueError("mp_momentum 必须在 [0,1)")
        self.steps = int(steps)
        self.decay = float(decay)
        self.threshold = float(threshold)
        self.scale = float(scale)
        self.learnable = bool(learnable)
        self.trsg = bool(trsg)
        self.surrogate = mode
        self.surrogate_kappa = float(surrogate_kappa)
        self.surrogate_width = float(surrogate_width)
        self.mp_init = bool(mp_init)
        self.mp_momentum = float(mp_momentum)
        # 统计采集默认开启；训练脚本可在训练步关闭，避免每个 LIF 的 GPU 同步。
        self.record_stats = True
        self.last_rate = 0.0
        self.last_zero_frac = 0.0
        self.last_one_frac = 0.0
        if self.mp_init:
            self.register_buffer("mp_mean", torch.tensor(0.0, dtype=torch.float32))
        else:
            self.register_buffer("mp_mean", None)
        if self.learnable:
            self.logit_decay = nn.Parameter(torch.tensor(
                math.log(self.decay / (1.0 - self.decay)), dtype=torch.float32))
            self.log_threshold = nn.Parameter(torch.tensor(
                math.log(self.threshold), dtype=torch.float32))
        else:
            self.register_parameter("logit_decay", None)
            self.register_parameter("log_threshold", None)

    def _params(self):
        if self.learnable:
            decay = torch.sigmoid(self.logit_decay).clamp(0.05, 0.95)
            # 避免 exp 溢出；阈值范围限制在 [0.05, 16.0]，与旧检查点的 0.15/12.0 兼容。
            th = torch.exp(self.log_threshold.clamp(max=math.log(16.0))).clamp(0.05, 16.0)
            return decay, th
        return self.decay, self.threshold

    def _spike_fn(self):
        if self.surrogate == "trsg":
            return ThresholdRobustSurrogateSpike, self.scale
        if self.surrogate == "atan":
            return AtanSurrogateSpike, self.surrogate_kappa
        if self.surrogate == "boxcar":
            return BoxcarSurrogateSpike, self.surrogate_width
        return SurrogateSpike, self.scale

    def forward(self, current: torch.Tensor) -> torch.Tensor:
        decay, th = self._params()
        if self.mp_init and self.mp_mean is not None:
            mem = torch.zeros_like(current) + self.mp_mean.detach().to(current.dtype)
        else:
            mem = torch.zeros_like(current)
        acc = torch.zeros_like(current)
        spike_fn, arg = self._spike_fn()
        th_detached = th.detach() if torch.is_tensor(th) else float(th)
        for _ in range(self.steps):
            mem = decay * mem + current
            s = spike_fn.apply(mem, th, arg)
            mem = mem - th_detached * s.detach()
            acc = acc + s
        if self.mp_init and self.mp_mean is not None and self.training:
            with torch.no_grad():
                final_mean = mem.detach().mean()
                self.mp_mean.mul_(self.mp_momentum).add_(
                    final_mean * (1.0 - self.mp_momentum))
        rate = acc / float(self.steps)
        if self.record_stats or not self.training:
            r = rate.detach()
            self.last_rate = float(r.mean().cpu().item())
            self.last_zero_frac = float((r == 0).float().mean().cpu().item())
            self.last_one_frac = float((r == 1).float().mean().cpu().item())
        return rate


class SpikingBlock(nn.Module):
    """直接替换连续骨干块：自研脉冲因果注意力 + 通道共激活 + 脉冲门控 FFN。"""

    def __init__(self, d: int, ff: int, heads: int, eps: float = 1e-5,
                 neuron_steps: int = 4, lif_decay: float = 0.8,
                 lif_threshold: float = 0.15, learnable_lif: bool = True,
                 attention_mode: str = "coact", attn_threshold: float = 0.0,
                 trsg: bool = False, residual_centering: bool = False,
                 branch_norm: bool = False, branch_gain_init: float = 0.5,
                 surrogate: str = "sigmoid", surrogate_kappa: float = 1.0,
                 surrogate_width: float = 1.0, mp_init: bool = False,
                 mp_momentum: float = 0.9):
        super().__init__()
        self.d = int(d)
        self.h = int(heads)
        self.dh = self.d // self.h
        self.kv = max(1, self.h // 2)
        self.eps = float(eps)
        self.attention_mode = str(attention_mode)
        self.attn_threshold = float(attn_threshold)
        self.residual_centering = bool(residual_centering)
        self.branch_norm = bool(branch_norm)
        self.last_attn_row_zero_frac = 0.0
        self.ln1 = nn.RMSNorm(self.d, eps=eps)
        self.ln2 = nn.RMSNorm(self.d, eps=eps)
        self.wq = nn.Linear(self.d, self.d, bias=False)
        self.wk = nn.Linear(self.d, self.kv * self.dh, bias=False)
        self.wv = nn.Linear(self.d, self.kv * self.dh, bias=False)
        self.wo = nn.Linear(self.d, self.d, bias=False)
        self.w1 = nn.Linear(self.d, ff, bias=False)
        self.wg = nn.Linear(self.d, ff, bias=False)
        self.w2 = nn.Linear(ff, self.d, bias=False)
        mk = lambda thr=lif_threshold: LIFSpikeRate(
            neuron_steps, lif_decay, thr, learnable=learnable_lif, trsg=trsg,
            surrogate=surrogate, surrogate_kappa=surrogate_kappa,
            surrogate_width=surrogate_width, mp_init=mp_init,
            mp_momentum=mp_momentum)
        # 6 个 LIF 模块/块：输入脉冲、Q/K/V 脉冲、注意力脉冲、FFN 门控脉冲
        self.spike_qkv = mk()   # 兼容旧命名：LN1 后输入脉冲
        self.spike_q = mk()
        self.spike_k = mk()
        self.spike_v = mk()
        attn_thr = float(attn_threshold) if float(attn_threshold) > 0.0 else float(lif_threshold)
        self.spike_attn = mk(attn_thr)
        self.spike_ff = mk()
        if self.branch_norm:
            self.branch_gain1 = nn.Parameter(torch.tensor(float(branch_gain_init), dtype=torch.float32))
            self.branch_gain2 = nn.Parameter(torch.tensor(float(branch_gain_init), dtype=torch.float32))
        else:
            self.register_parameter("branch_gain1", None)
            self.register_parameter("branch_gain2", None)

    def _branch_norm(self, z: torch.Tensor) -> torch.Tensor:
        rms = torch.rsqrt(z.pow(2).mean(dim=-1, keepdim=True) + self.eps)
        return z * rms

    def _lif_modules(self) -> dict:
        return {
            "qkv": self.spike_qkv,
            "q": self.spike_q,
            "k": self.spike_k,
            "v": self.spike_v,
            "attn": self.spike_attn,
            "ff": self.spike_ff,
        }

    def _rope(self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
        half = x.shape[-1] // 2
        x1, x2 = x[..., :half], x[..., half:]
        return torch.cat([x1 * cos - x2 * sin, x1 * sin + x2 * cos], dim=-1)

    def forward(self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
        B, T, D = x.shape
        H, Dh, kv = self.h, self.dh, self.kv
        h = self.ln1(x)
        h_sp = self.spike_qkv(h)
        q = self.wq(h_sp).view(B, T, H, Dh).transpose(1, 2)
        k = self.wk(h_sp).view(B, T, kv, Dh).transpose(1, 2)
        v = self.wv(h_sp).view(B, T, kv, Dh).transpose(1, 2)
        # Q/K/V 本身也经过 LIF 得到脉冲率。
        q = self.spike_q(q)
        k = self.spike_k(k)
        v = self.spike_v(v)
        q = self._rope(q, cos, sin)
        k = self._rope(k, cos, sin)
        rep = H // kv
        if rep > 1:
            k = k.repeat_interleave(rep, dim=1)
            v = v.repeat_interleave(rep, dim=1)
        if self.attention_mode == "sdsa":
            # 自研脉冲驱动因果自注意力：逐通道脉冲共激活 + 因果前缀和。
            # y_t[d] = q_t[d] * sum_{s<=t} k_s[d] * v_s[d] / (1 + sum_{s<=t} |k_s[d]|)
            # 不使用 softmax，也不退化为对历史位置的均匀平均。
            kv = k * v
            prefix = kv.cumsum(dim=2)
            den = k.abs().cumsum(dim=2).clamp_min(1.0)
            y = q * prefix / den
            y = self.spike_attn(y * 2.0)  # 保留第 5 个 LIF 脉冲读出
        else:
            # 旧版：自研通道级脉冲共激活 + 自补偿混合，避免低共激活时信息完全消失。
            coact = (q * k).mean(dim=2, keepdim=True)
            v = v * (0.5 + 0.5 * coact)
            # 因果脉冲注意力：无 softmax，用 LIF 脉冲率归一化权重。
            scores = torch.einsum("bhtd,bhsd->bhts", q, k) / math.sqrt(float(Dh))
            causal = torch.triu(torch.ones(T, T, dtype=torch.bool, device=x.device), diagonal=1)
            scores = scores.masked_fill(causal[None, None, :, :], 0.0)
            att_sp = self.spike_attn(scores * 4.0)
            if self.spike_attn.record_stats or not self.training:
                self.last_attn_row_zero_frac = float(
                    (att_sp.detach().sum(dim=-1) == 0).float().mean().cpu().item())
            denom = att_sp.sum(dim=-1, keepdim=True).clamp_min(1.0)
            att = att_sp / denom
            y = torch.einsum("bhts,bhsd->bhtd", att, v)
        y = y.transpose(1, 2).reshape(B, T, D)
        attn_branch = self.wo(y)
        if self.residual_centering:
            attn_branch = attn_branch - attn_branch.mean(dim=-1, keepdim=True)
        if self.branch_norm:
            attn_branch = self._branch_norm(attn_branch) * self.branch_gain1
        x = x + attn_branch
        # 脉冲门控 FFN：无 SiLU。
        h2 = self.ln2(x)
        gate = self.spike_ff(self.wg(h2) * 2.0)
        ffn_branch = self.w2(self.w1(h2) * gate)
        if self.residual_centering:
            ffn_branch = ffn_branch - ffn_branch.mean(dim=-1, keepdim=True)
        if self.branch_norm:
            ffn_branch = self._branch_norm(ffn_branch) * self.branch_gain2
        x = x + ffn_branch
        return x


class SpikingLM(nn.Module):
    """80M 直接替换骨干：参数主键兼容旧 npz，新增每块 12 个 LIF 可学习标量。"""

    def __init__(self, V: int = 860, d: int = 384, L: int = 6, ff: int = 1024,
                 heads: int = 8, max_seq: int = 320, rope_base: float = 10000.0,
                 rope_factor: float = 1.0, neuron_steps: int = 4,
                 lif_decay: float = 0.8, lif_threshold: float = 0.15,
                 learnable_lif: bool = True, attention_mode: str = "coact",
                 attn_threshold: float = 0.0, trsg: bool = False,
                 residual_centering: bool = False, branch_norm: bool = False,
                 branch_gain_init: float = 0.5,
                 surrogate: str = "sigmoid", surrogate_kappa: float = 1.0,
                 surrogate_width: float = 1.0, mp_init: bool = False,
                 mp_momentum: float = 0.9, neuron_init_spread: float = 0.0,
                 neuron_init_seed: int = 20261231):
        super().__init__()
        self.cfg = dict(
            vocab_size=int(V), d_model=int(d), n_layers=int(L), n_heads=int(heads),
            d_ff=int(ff), max_seq=int(max_seq), rope_base=float(rope_base),
            rope_factor=float(rope_factor), eps=1e-5,
            neuron_steps=int(neuron_steps), lif_decay=float(lif_decay),
            lif_threshold=float(lif_threshold), learnable_lif=bool(learnable_lif),
            arch="spiking_transformer_lif", attention=str(attention_mode),
            attn_threshold=float(attn_threshold),
            lif_modules_per_block=6, trsg=bool(trsg),
            residual_centering=bool(residual_centering),
            branch_norm=bool(branch_norm), branch_gain_init=float(branch_gain_init),
            surrogate=("trsg" if trsg else str(surrogate or "sigmoid").lower()),
            surrogate_kappa=float(surrogate_kappa),
            surrogate_width=float(surrogate_width),
            mp_init=bool(mp_init), mp_momentum=float(mp_momentum),
            neuron_init_spread=float(neuron_init_spread),
            neuron_init_seed=int(neuron_init_seed),
        )
        self.wte = nn.Embedding(self.cfg["vocab_size"], self.cfg["d_model"])
        self.blocks = nn.ModuleList([
            SpikingBlock(self.cfg["d_model"], self.cfg["d_ff"], self.cfg["n_heads"],
                         eps=self.cfg["eps"], neuron_steps=neuron_steps,
                         lif_decay=lif_decay, lif_threshold=lif_threshold,
                         learnable_lif=learnable_lif, attention_mode=attention_mode,
                         attn_threshold=attn_threshold, trsg=trsg,
                         residual_centering=residual_centering,
                         branch_norm=branch_norm, branch_gain_init=branch_gain_init,
                         surrogate=self.cfg["surrogate"],
                         surrogate_kappa=surrogate_kappa,
                         surrogate_width=surrogate_width,
                         mp_init=mp_init, mp_momentum=mp_momentum)
            for _ in range(self.cfg["n_layers"])
        ])
        self.lnf = nn.RMSNorm(self.cfg["d_model"], eps=1e-5)
        self._apply_neuron_init_spread(float(neuron_init_spread), int(neuron_init_seed))

    def _apply_neuron_init_spread(self, spread: float, seed: int) -> None:
        """确定性分散各 LIF 的初始 decay/threshold（NeuraTensor/NeuronSpark 思想）。

        spread=0 时完全不改动旧默认初始化；spread>0 时每个 LIF 的 decay 与阈值
        在基准值 ±spread 比例内按确定性准随机相位分散，避免 72 个 LIF 共用
        同一个 decay/threshold 导致同步饱和或同步静默。
        """
        if spread <= 0.0:
            return
        spread = min(0.95, float(spread))
        lifs = []
        for b in self.blocks:
            for role, lif in b._lif_modules().items():
                lifs.append((role, lif))
        for idx, (role, lif) in enumerate(lifs):
            def _u(k: int) -> float:
                x = math.sin((idx + 1) * 12.9898 + (k + 1) * 78.233
                             + float(seed) * 0.017) * 43758.5453
                return float(x - math.floor(x))
            base_decay = float(self.cfg["lif_decay"])
            base_thr = float(lif.threshold)
            decay = base_decay * (1.0 - spread + 2.0 * spread * _u(0))
            decay = min(0.95, max(0.05, decay))
            thr = base_thr * (1.0 - spread + 2.0 * spread * _u(1))
            thr = min(15.5, max(0.05, thr))
            if lif.learnable:
                lif.logit_decay.data.fill_(math.log(decay / (1.0 - decay)))
                lif.log_threshold.data.fill_(math.log(thr))
            lif.decay = float(decay)
            lif.threshold = float(thr)

    def _rope_tables(self, T: int, device):
        Dh = self.cfg["d_model"] // self.cfg["n_heads"]
        half = Dh // 2
        inv = 1.0 / (self.cfg["rope_base"] ** (
            torch.arange(0, half, device=device, dtype=torch.float32) * 2.0 / Dh))
        pos = (torch.arange(T, device=device, dtype=torch.float32)
               / max(1e-6, float(self.cfg.get("rope_factor", 1.0))))[:, None]
        ang = pos * inv[None, :]
        return ang.cos()[None, None], ang.sin()[None, None]

    def forward_embeds(self, x: torch.Tensor) -> torch.Tensor:
        cos, sin = self._rope_tables(x.shape[1], x.device)
        for b in self.blocks:
            x = b(x, cos, sin)
        # 直接输出 logits：80M 转换权重在 d_model^-0.5 缩放下 logits std≈0.058，
        # 会让交叉熵卡在 ln(860)=6.75 均匀分布附近；这里不做额外缩放。
        return self.lnf(x) @ self.wte.weight.t()

    def forward(self, ids: torch.Tensor) -> torch.Tensor:
        return self.forward_embeds(self.wte(ids))

    def forward_aux(self, ids: torch.Tensor):
        """返回最终 logits 与各中间层（除最后一层）辅助 logits，用于 AuxCE 深监督。"""
        x = self.wte(ids)
        cos, sin = self._rope_tables(x.shape[1], x.device)
        aux = []
        n = len(self.blocks)
        for i, b in enumerate(self.blocks):
            x = b(x, cos, sin)
            if i < n - 1:
                aux.append(self.lnf(x) @ self.wte.weight.t())
        logits = self.lnf(x) @ self.wte.weight.t()
        return logits, aux

    def set_stat_recording(self, flag: bool = True) -> None:
        """开关 LIF 统计采集；训练步关闭可避免每个 LIF 的逐元素 GPU 同步。"""
        for m in self.modules():
            if isinstance(m, LIFSpikeRate):
                m.record_stats = bool(flag)

    def spike_stats(self) -> dict:
        rates = []
        by_role = {}
        for b in self.blocks:
            for role, m in b._lif_modules().items():
                r = float(m.last_rate)
                rates.append(r)
                slot = by_role.setdefault(role, {"rates": [], "zero": [], "one": []})
                slot["rates"].append(r)
                slot["zero"].append(float(getattr(m, "last_zero_frac", 0.0)))
                slot["one"].append(float(getattr(m, "last_one_frac", 0.0)))
        role_stats = {}
        for role, slot in by_role.items():
            role_stats[role] = {
                "mean_firing_rate": round(float(np.mean(slot["rates"])), 4) if slot["rates"] else 0.0,
                "zero_frac": round(float(np.mean(slot["zero"])), 4) if slot["zero"] else 0.0,
                "one_frac": round(float(np.mean(slot["one"])), 4) if slot["one"] else 0.0,
            }
        attn_zero = [float(getattr(b, "last_attn_row_zero_frac", 0.0)) for b in self.blocks]
        out = {
            "lif_layers": len(rates),
            "mean_firing_rate": round(float(np.mean(rates)), 4) if rates else 0.0,
            "min_firing_rate": round(float(np.min(rates)), 4) if rates else 0.0,
            "max_firing_rate": round(float(np.max(rates)), 4) if rates else 0.0,
            "by_role": role_stats,
        }
        if attn_zero:
            out["attn_zero_row_frac"] = round(float(np.mean(attn_zero)), 4)
        return out

    def export_npz(self, path, extra_meta: Optional[dict] = None):
        p = dict()
        p["wte"] = self.wte.weight.detach().cpu().numpy().astype(np.float32)
        for i, b in enumerate(self.blocks):
            es = lambda x: np.ascontiguousarray(x.detach().cpu().numpy().T.astype(np.float32))
            p[f"l{i}.ln1"] = b.ln1.weight.detach().cpu().numpy().astype(np.float32)
            p[f"l{i}.wq"] = es(b.wq.weight)
            p[f"l{i}.wk"] = es(b.wk.weight)
            p[f"l{i}.wv"] = es(b.wv.weight)
            p[f"l{i}.wo"] = es(b.wo.weight)
            p[f"l{i}.ln2"] = b.ln2.weight.detach().cpu().numpy().astype(np.float32)
            p[f"l{i}.w1"] = es(b.w1.weight)
            p[f"l{i}.wg"] = es(b.wg.weight)
            p[f"l{i}.w2"] = es(b.w2.weight)
            for nm, lif in b._lif_modules().items():
                if lif.learnable:
                    p[f"l{i}.lif.{nm}.logit_decay"] = np.array(
                        float(lif.logit_decay.detach().cpu()), dtype=np.float32)
                    p[f"l{i}.lif.{nm}.log_threshold"] = np.array(
                        float(lif.log_threshold.detach().cpu()), dtype=np.float32)
                if lif.mp_init and lif.mp_mean is not None:
                    p[f"l{i}.lif.{nm}.mp_mean"] = np.array(
                        float(lif.mp_mean.detach().cpu()), dtype=np.float32)
            if b.branch_norm:
                p[f"l{i}.branch_gain1"] = np.array(float(b.branch_gain1.detach().cpu()), dtype=np.float32)
                p[f"l{i}.branch_gain2"] = np.array(float(b.branch_gain2.detach().cpu()), dtype=np.float32)
        p["ln_f"] = self.lnf.weight.detach().cpu().numpy().astype(np.float32)
        meta = dict(self.cfg)
        meta["n_kv_heads"] = max(1, self.cfg["n_heads"] // 2)
        if extra_meta:
            meta.update(extra_meta)
        p["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(str(out), **p)
        return out

    @classmethod
    def from_npz(cls, path, **overrides):
        z = np.load(str(path), allow_pickle=False)
        cfg = {}
        if "__meta__" in z.files:
            try:
                cfg = json.loads(str(z["__meta__"].item()))
            except Exception:
                cfg = {}
        cfg.update(overrides or {})
        kw = {}
        for meta_key, arg_key in (
            ("vocab_size", "V"), ("d_model", "d"), ("n_layers", "L"),
            ("d_ff", "ff"), ("n_heads", "heads"), ("max_seq", "max_seq"),
            ("rope_base", "rope_base"), ("rope_factor", "rope_factor"),
            ("neuron_steps", "neuron_steps"), ("lif_decay", "lif_decay"),
            ("lif_threshold", "lif_threshold"),
        ):
            if meta_key in cfg:
                kw[arg_key] = cfg[meta_key]
        if "learnable_lif" in cfg:
            kw["learnable_lif"] = bool(cfg["learnable_lif"])
        if "attention_mode" in cfg:
            kw["attention_mode"] = str(cfg["attention_mode"])
        if "attn_threshold" in cfg:
            kw["attn_threshold"] = float(cfg["attn_threshold"])
        for bk, ak in (("trsg", "trsg"), ("residual_centering", "residual_centering"),
                       ("branch_norm", "branch_norm"), ("mp_init", "mp_init")):
            if bk in cfg:
                kw[ak] = bool(cfg[bk])
        if "branch_gain_init" in cfg:
            kw["branch_gain_init"] = float(cfg["branch_gain_init"])
        if "surrogate" in cfg:
            kw["surrogate"] = str(cfg["surrogate"])
        for fk in ("surrogate_kappa", "surrogate_width", "mp_momentum",
                   "neuron_init_spread"):
            if fk in cfg:
                kw[fk] = float(cfg[fk])
        if "neuron_init_seed" in cfg:
            kw["neuron_init_seed"] = int(cfg["neuron_init_seed"])
        model = cls(**kw)
        model.load_numpy_params(path)
        return model

    def load_numpy_params(self, path):
        z = np.load(str(path), allow_pickle=False)
        self.wte.weight.data.copy_(torch.from_numpy(z["wte"]))
        for i, b in enumerate(self.blocks):
            b.ln1.weight.data.copy_(torch.from_numpy(z[f"l{i}.ln1"]))
            b.wq.weight.data.copy_(torch.from_numpy(z[f"l{i}.wq"].T))
            b.wk.weight.data.copy_(torch.from_numpy(z[f"l{i}.wk"].T))
            b.wv.weight.data.copy_(torch.from_numpy(z[f"l{i}.wv"].T))
            b.wo.weight.data.copy_(torch.from_numpy(z[f"l{i}.wo"].T))
            b.ln2.weight.data.copy_(torch.from_numpy(z[f"l{i}.ln2"]))
            b.w1.weight.data.copy_(torch.from_numpy(z[f"l{i}.w1"].T))
            b.wg.weight.data.copy_(torch.from_numpy(z[f"l{i}.wg"].T))
            b.w2.weight.data.copy_(torch.from_numpy(z[f"l{i}.w2"].T))
            for nm, lif in b._lif_modules().items():
                kd = f"l{i}.lif.{nm}.logit_decay"
                kt = f"l{i}.lif.{nm}.log_threshold"
                if lif.learnable and kd in z.files and kt in z.files:
                    lif.logit_decay.data.copy_(torch.tensor(float(z[kd].item())))
                    lif.log_threshold.data.copy_(torch.tensor(float(z[kt].item())))
                km = f"l{i}.lif.{nm}.mp_mean"
                if lif.mp_init and lif.mp_mean is not None and km in z.files:
                    lif.mp_mean.data.copy_(torch.tensor(float(z[km].item())))
            if b.branch_norm:
                for gk in ("branch_gain1", "branch_gain2"):
                    if f"l{i}.{gk}" in z.files:
                        getattr(b, gk).data.copy_(torch.tensor(float(z[f"l{i}.{gk}"].item())))
        self.lnf.weight.data.copy_(torch.from_numpy(z["ln_f"]))
        return self


def convert_torchlm_to_spiking(lm, **neuron_overrides):
    """把同构连续/旧 LIF 权重 1:1 复制进 SpikingLM（同参数键/形状）。

    注意：只转换权重结构，不保证连续模型质量在脉冲动力学下保持；
    转换后必须用目标任务门禁重新校准/训练。
    """
    cfg = getattr(lm, "cfg", {})
    kw = dict(
        V=int(cfg.get("vocab_size", getattr(lm.wte, "num_embeddings", 860))),
        d=int(cfg.get("d_model", lm.wte.embedding_dim)),
        L=int(cfg.get("n_layers", len(lm.blocks))),
        ff=int(cfg.get("d_ff", 1024)), heads=int(cfg.get("n_heads", 8)),
        max_seq=int(cfg.get("max_seq", 320)),
        rope_base=float(cfg.get("rope_base", 10000.0)),
        rope_factor=float(cfg.get("rope_factor", 1.0)),
        learnable_lif=bool(cfg.get("learnable_lif", True)),
    )
    kw.update(neuron_overrides or {})
    new = SpikingLM(**kw)
    new.load_state_dict(lm.state_dict(), strict=True)
    return new
