# -*- coding: utf-8 -*-
"""青龙 80M 自研 LIF 脉冲骨干：Colab GPU 真实语料继续训练。

输入：
  --weights 80M 原始连续权重 `.npz`（结构参数由 __meta__ 自动读取，直接装入 SpikingLM）
  --data    真实训练语料 `.npz`（ids/tg/lens/split，v4 82M tokens）
输出：
  latest_lif_80m.npz、best_lif_80m.npz、train_state.pt、progress.json、training_report.json

说明：从连续 Transformer 权重转换到 LIF 后，脉冲动力学与连续模型不同，必须用真实
语料重新训练/校准；脚本不把转换权重或中间检查点当作门禁通过。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.spiking_transformer import SpikingLM, relational_consistency_loss  # noqa: E402
from experiments.continuous_ref import ContinuousLM  # noqa: E402
from experiments.auto_adjust import AutoAdjustConfig, AutoAdjuster  # noqa: E402


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def copy_to_drive(src: Path, dst_dir: Path | None) -> None:
    if dst_dir is None:
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    if dst.resolve() == src.resolve():
        return
    last_exc = None
    for _ in range(3):
        try:
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            return
        except Exception as exc:  # Drive FUSE 偶发超时，重试并保留本地文件
            last_exc = exc
            time.sleep(2.0)
    print(f"[warn] copy_to_drive failed for {src}: {last_exc}", flush=True)


def make_batch(ids, tg, lens, idx, seq, rng, avoid_empty: bool = False):
    B = len(idx)
    x = np.zeros((B, seq), dtype=np.int64)
    y = np.full((B, seq), -100, dtype=np.int64)
    for j, i in enumerate(idx):
        L = int(lens[i])
        if L <= 0:
            continue
        if L <= seq or rng is None:
            s = 0
            n = min(L, seq)
        else:
            n = seq
            s = int(rng.integers(0, L - seq + 1))
            if avoid_empty and not bool((tg[i, s:s + n] != -100).any()):
                # 随机裁剪没有落到监督区时，改为围绕一个随机目标位置取窗，
                # 保证该样本对 loss 有贡献（而不是反复随机重试）。
                pos = np.flatnonzero(tg[i, :L] != -100)
                if len(pos):
                    t = int(pos[int(rng.integers(0, len(pos)))])
                    off = int(rng.integers(0, n))
                    s = min(max(0, t - off), L - n)
        x[j, :n] = ids[i, s:s + n]
        y[j, :n] = tg[i, s:s + n]
    return torch.from_numpy(x), torch.from_numpy(y)


def build_easy_order(ids, tg, lens, idx):
    """按目标 token 平均负对数频率（unigram 惊奇度）升序排列训练样本。

    低惊奇度（高频词为主）视为易样本，供 curriculum warmup 使用；仅基于训练 split
    统计词频，不接触验证集标签分布。
    """
    idx = np.asarray(idx)
    V = int(max(int(ids.max()) + 1, int(tg.max()) + 1, 1))
    freq = np.zeros(V, dtype=np.float64)
    ys = []
    for i in idx:
        L = int(lens[i])
        y = tg[i, :L]
        y = y[y != -100]
        ys.append(y)
        if y.size:
            freq += np.bincount(y, minlength=V)
    total = float(freq.sum())
    logp = np.log(np.maximum(freq, 1.0) / max(total, 1.0))
    scores = np.asarray([
        float(-logp[y].mean()) if y.size else 0.0 for y in ys
    ], dtype=np.float64)
    order = np.argsort(scores, kind="stable")
    return idx[order], scores


def lr_at(rel_step: int, steps_this_run: int, lr: float, min_lr: float,
          warmup: int, schedule: str = "cosine", wsd_decay_frac: float = 0.2) -> float:
    """学习率调度：constant / cosine / WSD（warmup-stable-decay）。"""
    if schedule == "constant":
        return float(lr)
    steps_this_run = max(1, int(steps_this_run))
    warmup = max(0, int(warmup))
    if warmup > 0 and rel_step < warmup:
        return float(lr) * float(rel_step + 1) / float(warmup)
    if schedule == "wsd":
        frac = min(0.95, max(0.0, float(wsd_decay_frac)))
        decay_steps = max(1, int(round(steps_this_run * frac)))
        stable_end = max(warmup, steps_this_run - decay_steps)
        if rel_step < stable_end:
            return float(lr)
        p = min(1.0, max(0.0, (rel_step - stable_end) / float(decay_steps)))
        return float(min_lr) + (float(lr) - float(min_lr)) * (1.0 - p)
    p = min(1.0, max(0.0, (rel_step - warmup) / max(1, steps_this_run - warmup)))
    return float(min_lr) + 0.5 * (float(lr) - float(min_lr)) * (1.0 + math.cos(math.pi * p))


@torch.no_grad()
def evaluate(model, ids, tg, lens, val_idx, seq, batch, device, max_batches=None):
    """全序列覆盖评估：按 seq 非重叠分块覆盖每个验证 pair 的全部监督 token。

    旧实现只取每个 pair 的前 seq 个 token，长上下文样本的后半段回答完全
    不参与评测（224 pairs 实际只评到 9,074 / 118,773 个目标 token）。
    """
    model.eval()
    prev_record = None
    if hasattr(model, "set_stat_recording"):
        prev_record = bool(getattr(next((m for m in model.modules()
                                         if hasattr(m, "record_stats")), model),
                                   "record_stats", True))
        model.set_stat_recording(True)
    order = list(val_idx)
    if max_batches is not None and int(max_batches) > 0:
        order = order[: int(max_batches) * int(batch)]
    tasks = []
    seq_i = int(seq)
    for i in order:
        L = int(lens[i])
        if L <= 0:
            continue
        for s in range(0, L, seq_i):
            n = min(seq_i, L - s)
            if bool((tg[i, s:s + n] != -100).any()):
                tasks.append((int(i), int(s), int(n)))
    tot_loss = 0.0
    ntok = 0
    correct = 0
    top5 = 0
    backbone_correct = 0
    local_tok_correct = 0
    try:
        for b0 in range(0, len(tasks), int(batch)):
            chunk = tasks[b0:b0 + int(batch)]
            x = np.zeros((len(chunk), seq_i), dtype=np.int64)
            y = np.full((len(chunk), seq_i), -100, dtype=np.int64)
            for j, (i, s, n) in enumerate(chunk):
                x[j, :n] = ids[i, s:s + n]
                y[j, :n] = tg[i, s:s + n]
            xt = torch.from_numpy(x).to(device)
            yt = torch.from_numpy(y).to(device)
            comp = None
            if hasattr(model, "forward_components"):
                comp = model.forward_components(xt)
                logits = comp["logits"]
            else:
                logits = model(xt)
            flat = logits.reshape(-1, logits.shape[-1]).float()
            tgf = yt.reshape(-1)
            m = tgf != -100
            if int(m.sum()) == 0:
                continue
            sel = flat[m]
            tsel = tgf[m]
            if comp is not None:
                bsel = comp["backbone_logits"].reshape(-1, logits.shape[-1]).float()[m]
                backbone_correct += int((bsel.argmax(-1) == tsel).sum().item())
                lsel = comp["local_token_logits"].reshape(-1, logits.shape[-1]).float()[m]
                local_tok_correct += int((lsel.argmax(-1) == tsel).sum().item())
            loss = F.cross_entropy(sel, tsel, reduction="sum")
            tot_loss += float(loss.item())
            ntok += int(tsel.numel())
            correct += int((sel.argmax(-1) == tsel).sum().item())
            k = min(5, sel.shape[-1])
            top5 += int((sel.topk(k, dim=-1).indices == tsel[:, None]).any(-1).sum().item())
            del logits, flat, sel
    finally:
        model.train()
        if prev_record is not None and hasattr(model, "set_stat_recording"):
            model.set_stat_recording(prev_record)
    val_loss = tot_loss / max(1, ntok)
    return {
        "val_loss": round(val_loss, 6),
        "val_token_acc": round(correct / max(1, ntok), 6),
        "val_backbone_token_acc": round(backbone_correct / max(1, ntok), 6),
        "val_local_tok_only_acc": round(local_tok_correct / max(1, ntok), 6),
        "val_top5_acc": round(top5 / max(1, ntok), 6),
        "val_bits_per_token": round(val_loss / math.log(2.0), 6),
        "val_perplexity": round(math.exp(min(val_loss, 50.0)), 4),
        "val_tokens": int(ntok),
        "val_pairs": int(len(order)),
        "val_windows": int(len(tasks)),
        "val_batches": int(math.ceil(len(tasks) / max(1, int(batch)))),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out-dir", default="/content/lif_out")
    ap.add_argument("--drive-dir", default="")
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--seq", type=int, default=256)
    ap.add_argument("--eval-seq", type=int, default=256)
    ap.add_argument("--eval-batch", type=int, default=1)
    ap.add_argument("--eval-batches", type=int, default=16)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--min-lr", type=float, default=2e-5)
    ap.add_argument("--warmup", type=int, default=20)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--grad-clip", type=float, default=1.0)
    ap.add_argument("--neuron-steps", type=int, default=4)
    ap.add_argument("--lif-decay", type=float, default=0.8)
    ap.add_argument("--lif-threshold", type=float, default=0.15)
    ap.add_argument("--log-every", type=int, default=5)
    ap.add_argument("--eval-every", type=int, default=25)
    ap.add_argument("--save-every", type=int, default=50)
    ap.add_argument("--seed", type=int, default=20261231)
    ap.add_argument("--amp", type=int, default=1)
    ap.add_argument("--resume", default="")
    ap.add_argument("--resume-state", default="")
    ap.add_argument("--start-step", type=int, default=0)
    ap.add_argument("--load-optimizer", type=int, default=1)
    ap.add_argument("--lr-schedule", default="cosine", choices=["cosine", "constant", "wsd"])
    ap.add_argument("--wsd-decay-frac", type=float, default=0.2)
    ap.add_argument("--curriculum-steps", type=int, default=0,
                    help=">0 时前 N 步启用由易到难的 curriculum warmup，之后回到均匀采样")
    ap.add_argument("--curriculum-start-frac", type=float, default=0.25,
                    help="curriculum warmup 初始易样本池占比（0~1，逐步线性扩到 1）")
    ap.add_argument("--skip-loss", type=float, default=0.0)
    ap.add_argument("--stop-loss-ratio", type=float, default=0.0)
    ap.add_argument("--gate-acc", type=float, default=0.80)
    ap.add_argument("--baseline-val-loss", type=float, default=0.0,
                    help=">0 时作为初始 best_val_loss，避免续训起点优于本轮时仍把更差检查点当 best")
    ap.add_argument("--attention-mode", default="coact", choices=["coact", "sdsa", "overlap", "dualgate"])
    ap.add_argument("--logit-scale", type=float, default=1.0)
    ap.add_argument("--reset-neurons", type=int, default=0)
    ap.add_argument("--disable-local-w", type=int, default=0)
    ap.add_argument("--attn-threshold", type=float, default=12.0)
    ap.add_argument("--attn-out-threshold", type=float, default=0.0)
    ap.add_argument("--attn-power", type=float, default=2.0)
    ap.add_argument("--teacher", default="")
    ap.add_argument("--kd-alpha", type=float, default=0.0)
    ap.add_argument("--kd-temp", type=float, default=2.0)
    ap.add_argument("--relational-alpha", type=float, default=0.0,
                    help="token 关系一致性蒸馏损失权重（跨深度关系对齐，0 表示关闭）")
    ap.add_argument("--relational-max-tokens", type=int, default=64,
                    help="关系蒸馏每个样本参与 Gram 对齐的最大 token 数")
    ap.add_argument("--feat-alpha", type=float, default=0.0,
                    help=">0 时启用 ANN 教师隐藏层余弦对齐蒸馏（自研实现）")
    ap.add_argument("--feat-layers", default="0,5,11",
                    help="特征对齐层，逗号分隔；填 all 表示全部层")
    ap.add_argument("--kd-topk", type=int, default=0,
                    help=">0 时仅对教师 top-K 概率重归一化后计算 KD（通用 top-K 蒸馏配方）")
    ap.add_argument("--anchor-alpha", type=float, default=0.0,
                    help=">0 时启用同前缀策略锚定 KL(student||reference)（通用锚定配方）")
    ap.add_argument("--anchor-temp", type=float, default=1.0)
    ap.add_argument("--spike-reg-alpha", type=float, default=0.0,
                    help=">0 时启用层间脉冲发放率偏差正则：mean((rate_student-rate_reference)^2)")
    ap.add_argument("--onpolicy-alpha", type=float, default=0.0,
                    help=">0 时启用自生成前缀蒸馏：用学生 argmax 替换前缀后半段后再与教师 KD 对齐（单步近似）")
    ap.add_argument("--onpolicy-start", type=int, default=8,
                    help="自生成前缀起始位置（前 onpolicy-start 个 token 保留语料前缀）")
    ap.add_argument("--ema-decay", type=float, default=0.0,
                    help=">0 时启用权重 EMA（文献依据：SWA/EMA 平滑训练轨迹，降低后期验证波动）")
    ap.add_argument("--trsg", type=int, default=0)
    ap.add_argument("--surrogate", default="auto",
                    choices=["auto", "sigmoid", "trsg", "atan", "boxcar"])
    ap.add_argument("--surrogate-kappa", type=float, default=1.0)
    ap.add_argument("--surrogate-width", type=float, default=1.0)
    ap.add_argument("--mp-init", type=int, default=0)
    ap.add_argument("--mp-momentum", type=float, default=0.9)
    ap.add_argument("--neuron-init-spread", type=float, default=0.0)
    ap.add_argument("--neuron-init-seed", type=int, default=20261231)
    ap.add_argument("--aux-ce-weight", type=float, default=0.0)
    ap.add_argument("--aux-ce-decay", type=float, default=0.5)
    ap.add_argument("--avoid-empty-windows", type=int, default=1)
    ap.add_argument("--homeostasis", type=int, default=0,
                    help="启用 LIF 发放率稳态阈值控制器（1 开/0 关）")
    ap.add_argument("--homeo-target", type=float, default=0.35,
                    help="稳态阈值控制器的目标平均发放率（0~1）")
    ap.add_argument("--homeo-beta", type=float, default=0.02,
                    help="稳态阈值积分步长")
    ap.add_argument("--homeo-clip", type=float, default=0.5,
                    help="稳态阈值缩放对数范围 ±clip")
    ap.add_argument("--residual-centering", type=int, default=0)
    ap.add_argument("--branch-norm", type=int, default=0)
    ap.add_argument("--branch-gain-init", type=float, default=0.5)
    ap.add_argument("--nat-comp", type=int, default=0)
    ap.add_argument("--grad-skip-norm", type=float, default=0.0)
    ap.add_argument("--freeze-neuron-params", type=int, default=0)
    ap.add_argument("--param-clip-norm", type=float, default=0.0)
    ap.add_argument("--local-context", type=int, default=0)
    ap.add_argument("--freeze-backbone", type=int, default=0)
    # 自适应调整（自动学习率/蒸馏权重/正则/课程重启），配合 auto_train_to_3_5b.py 使用。
    ap.add_argument("--auto-adjust", type=int, default=0)
    ap.add_argument("--auto-patience", type=int, default=2)
    ap.add_argument("--auto-lr-up", type=float, default=1.15)
    ap.add_argument("--auto-lr-down", type=float, default=0.70)
    ap.add_argument("--auto-max-lr-scale", type=float, default=3.0)
    ap.add_argument("--auto-min-lr-scale", type=float, default=0.20)
    ap.add_argument("--auto-kd-up", type=float, default=1.10)
    ap.add_argument("--auto-kd-down", type=float, default=0.85)
    ap.add_argument("--auto-max-kd-scale", type=float, default=1.60)
    ap.add_argument("--auto-wd-up", type=float, default=1.20)
    ap.add_argument("--auto-max-wd-scale", type=float, default=3.0)
    ap.add_argument("--auto-curriculum-restart", type=int, default=0)
    ap.add_argument("--auto-curriculum-start-frac", type=float, default=0.35)
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    drive_dir = Path(args.drive_dir) if args.drive_dir else None
    out_dir.mkdir(parents=True, exist_ok=True)
    if drive_dir:
        drive_dir.mkdir(parents=True, exist_ok=True)

    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.cuda.manual_seed_all(args.seed)
    rng = np.random.default_rng(args.seed)

    use_ddp = int(os.environ.get("WORLD_SIZE", "1")) > 1
    rank = 0
    world_size = 1
    if use_ddp:
        if not torch.cuda.is_available():
            raise RuntimeError("DDP requires CUDA")
        dist.init_process_group(backend="nccl")
        rank = dist.get_rank()
        world_size = dist.get_world_size()
        torch.cuda.set_device(rank)
        device = torch.device(f"cuda:{rank}")
    else:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    gpu_name = torch.cuda.get_device_name(device) if device.type == "cuda" else "cpu"
    is_main = (rank == 0)
    if use_ddp and rank != 0:
        rng = np.random.default_rng(args.seed + 7919 * rank)
    print(f"[{now()}] device={device} gpu={gpu_name} rank={rank}/{world_size} ddp={use_ddp}", flush=True)

    D = np.load(args.data, allow_pickle=False)
    ids = D["ids"].astype(np.int64)
    tg = D["tg"].astype(np.int64)
    lens = D["lens"].astype(np.int64)
    split = D["split"].astype(np.int64)
    train_idx = np.where(split == 0)[0]
    val_idx = np.where(split == 1)[0]
    data_stats = {
        "pairs": int(len(ids)), "train_pairs": int(len(train_idx)),
        "val_pairs": int(len(val_idx)), "tokens": int(lens.sum()),
        "vocab_size": int(D["vocab_size"]), "max_seq": int(D["max_seq"]),
    }
    print(f"[{now()}] data={data_stats}", flush=True)
    easy_order = None
    if int(args.curriculum_steps) > 0 or (bool(args.auto_adjust) and int(args.auto_curriculum_restart) > 0):
        easy_order, _cur_scores = build_easy_order(ids, tg, lens, train_idx)
        if int(args.curriculum_steps) > 0:
            print(f"[{now()}] curriculum warmup steps={args.curriculum_steps} "
                  f"start_frac={args.curriculum_start_frac} easy_order={len(easy_order)}", flush=True)
        else:
            print(f"[{now()}] adaptive curriculum ready easy_order={len(easy_order)} "
                  f"restart_steps={args.auto_curriculum_restart}", flush=True)

    # 原始连续 80M 权重直接装入同构 SpikingLM（LIF 标量使用初始化值）。
    def resolve_weight_path(p: str) -> str:
        pp = Path(p)
        if pp.is_dir():
            for name in ("best_lif_80m.npz", "latest_lif_80m.npz"):
                cand = pp / name
                if cand.exists():
                    return str(cand)
        return str(pp)

    model_kwargs = dict(
        neuron_steps=args.neuron_steps, lif_decay=args.lif_decay,
        lif_threshold=args.lif_threshold, learnable_lif=True,
        attention_mode=args.attention_mode, attn_threshold=args.attn_threshold,
        attn_out_threshold=args.attn_out_threshold, attn_power=args.attn_power,
        trsg=bool(args.trsg), residual_centering=bool(args.residual_centering),
        branch_norm=bool(args.branch_norm), branch_gain_init=float(args.branch_gain_init),
        surrogate_kappa=float(args.surrogate_kappa),
        surrogate_width=float(args.surrogate_width),
        mp_init=bool(args.mp_init), mp_momentum=float(args.mp_momentum),
        neuron_init_spread=float(args.neuron_init_spread),
        neuron_init_seed=int(args.neuron_init_seed), local_context=bool(args.local_context),
        logit_scale=float(args.logit_scale), homeostasis=bool(args.homeostasis),
        homeo_target=float(args.homeo_target), homeo_beta=float(args.homeo_beta),
        homeo_clip=float(args.homeo_clip))
    if str(args.surrogate) not in ("", "auto"):
        model_kwargs["surrogate"] = str(args.surrogate)

    resume_state = None
    if args.resume:
        resume_path = resolve_weight_path(args.resume)
        model = SpikingLM.from_npz(resume_path, **model_kwargs)
        start_step = int(args.start_step)
        state_path = args.resume_state
        if state_path and Path(state_path).is_dir():
            state_path = str(Path(state_path) / "train_state.pt")
        if state_path and Path(state_path).exists():
            resume_state = torch.load(state_path, map_location="cpu")
            if start_step <= 0:
                start_step = int(resume_state.get("step", 0))
        elif Path(resume_path + ".step").exists():
            start_step = int(torch.load(resume_path + ".step", map_location="cpu").get("step", start_step))
        init_source = resume_path
    else:
        model = SpikingLM.from_npz(args.weights, **model_kwargs)
        start_step = 0
        init_source = args.weights
    model.to(device)
    if bool(args.reset_neurons) and hasattr(model, "reset_neuron_parameters"):
        model.reset_neuron_parameters(args.lif_decay, args.lif_threshold,
                                      spread=float(args.neuron_init_spread),
                                      seed=int(args.neuron_init_seed))
        print(f"[{now()}] reset neuron params decay={args.lif_decay} threshold={args.lif_threshold} spread={args.neuron_init_spread}", flush=True)
    if bool(args.disable_local_w) and getattr(model, "local_w", None) is not None:
        with torch.no_grad():
            model.local_w.weight.zero_()
        model.local_w.weight.requires_grad_(False)
        print(f"[{now()}] disabled local_w residual head (zeroed + frozen)", flush=True)
    model.train()
    if hasattr(model, "set_stat_recording"):
        model.set_stat_recording(False)  # 训练步关闭逐 LIF 统计同步
    if bool(args.freeze_neuron_params):
        frozen = 0
        for nm, par in model.named_parameters():
            if nm.endswith("logit_decay") or nm.endswith("log_threshold"):
                par.requires_grad_(False)
                frozen += 1
        print(f"[{now()}] frozen neuron params={frozen}", flush=True)
    if bool(args.freeze_backbone):
        frozen_b = 0
        for nm, par in model.named_parameters():
            if not nm.startswith("local_"):
                par.requires_grad_(False); frozen_b += 1
        for nm, par in model.named_parameters():
            if nm.startswith("local_"):
                print(f"[{now()}] local trainable {nm} shape={tuple(par.shape)} req={par.requires_grad}", flush=True)
        print(f"[{now()}] frozen backbone params={frozen_b}", flush=True)
    n_params = int(sum(p.numel() for p in model.parameters()))
    n_lif = int(sum(1 for m in model.modules() if hasattr(m, "last_rate") and hasattr(m, "logit_decay")))
    print(f"[{now()}] model params={n_params} lif_layers={n_lif} init={init_source}", flush=True)

    teacher = None
    if args.teacher and args.kd_alpha > 0.0:
        teacher = ContinuousLM.from_npz(args.teacher).to(device).eval()
        for p in teacher.parameters():
            p.requires_grad_(False)
        print(f"[{now()}] teacher={args.teacher} kd_alpha={args.kd_alpha} kd_temp={args.kd_temp}", flush=True)

    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=args.weight_decay, betas=(0.9, 0.95))
    scaler = torch.cuda.amp.GradScaler(enabled=(device.type == "cuda" and bool(args.amp)))
    if resume_state is not None and bool(args.load_optimizer):
        try:
            opt.load_state_dict(resume_state["optimizer"])
            if scaler.is_enabled() and resume_state.get("scaler") is not None:
                scaler.load_state_dict(resume_state["scaler"])
            print(f"[{now()}] restored optimizer/scaler state step={start_step}", flush=True)
        except Exception as exc:
            print(f"[{now()}] WARN could not restore optimizer state: {exc}", flush=True)

    auto_cfg = AutoAdjustConfig(
        enabled=bool(args.auto_adjust), patience=int(args.auto_patience),
        lr_up=float(args.auto_lr_up), lr_down=float(args.auto_lr_down),
        max_lr_scale=float(args.auto_max_lr_scale), min_lr_scale=float(args.auto_min_lr_scale),
        kd_up=float(args.auto_kd_up), kd_down=float(args.auto_kd_down),
        max_kd_scale=float(args.auto_max_kd_scale),
        wd_up=float(args.auto_wd_up), max_wd_scale=float(args.auto_max_wd_scale),
        curriculum_restart_steps=int(args.auto_curriculum_restart),
        curriculum_restart_start_frac=float(args.auto_curriculum_start_frac),
    )
    auto_adjuster = AutoAdjuster(auto_cfg)
    if resume_state is not None and isinstance(resume_state.get("auto_adjust"), dict):
        auto_adjuster.load_state_dict(resume_state["auto_adjust"])
        print(f"[{now()}] restored auto_adjust state lr_scale={auto_adjuster.state.lr_scale:.4f} "
              f"kd_scale={auto_adjuster.state.kd_scale:.4f}", flush=True)

    steps_this_run = max(1, int(args.steps) - int(start_step))
    ema_decay = float(args.ema_decay)
    ema_params = None
    if ema_decay > 0.0:
        ema_params = {k: v.detach().clone() for k, v in model.named_parameters() if v.requires_grad}
        print(f"[{now()}] EMA enabled decay={ema_decay} tensors={len(ema_params)}", flush=True)

    def lr_for(rel_step: int) -> float:
        return lr_at(rel_step, steps_this_run, args.lr, args.min_lr,
                     args.warmup, args.lr_schedule, args.wsd_decay_frac)

    def grad_component_norms(m) -> tuple[float, float]:
        w2 = 0.0
        n2 = 0.0
        for nm, par in m.named_parameters():
            if par.grad is None:
                continue
            s = float(par.grad.detach().pow(2).sum().item())
            if nm.endswith("logit_decay") or nm.endswith("log_threshold"):
                n2 += s
            else:
                w2 += s
        return math.sqrt(w2), math.sqrt(n2)

    def apply_nat_comp(m) -> None:
        """自然梯度补偿：把脉冲参数梯度转换到 decay/threshold 空间。"""
        with torch.no_grad():
            for nm, par in m.named_parameters():
                if par.grad is None:
                    continue
                if nm.endswith("logit_decay"):
                    d = torch.sigmoid(par).clamp(0.05, 0.95)
                    par.grad.div_(torch.clamp(d * (1.0 - d), min=1.0 / 64.0))
                elif nm.endswith("log_threshold"):
                    th = torch.exp(par.detach().clamp(max=math.log(16.0))).clamp(0.05, 16.0)
                    par.grad.div_(th.clamp_min(0.1))

    def clip_per_param(m, max_norm: float) -> int:
        """逐参数梯度范数上限，避免单一 embedding/attention 张量淹没全层梯度。"""
        if max_norm <= 0.0:
            return 0
        clipped = 0
        with torch.no_grad():
            for par in m.parameters():
                if par.grad is None:
                    continue
                g = par.grad.detach()
                n = float(torch.linalg.vector_norm(g).item())
                if n > max_norm:
                    par.grad.mul_(float(max_norm) / (n + 1e-12))
                    clipped += 1
        return clipped

    t0 = time.time()
    log_path = out_dir / "train_log.jsonl"
    progress = {
        "status": "running", "started": now(), "gpu": gpu_name, "device": str(device),
        "params": n_params, "lif_layers": n_lif, "data": data_stats,
        "steps_total": int(args.steps), "start_step": int(start_step), "step": int(start_step),
        "batch": int(args.batch),
        "seq": int(args.seq), "lr": float(args.lr), "amp": bool(args.amp),
        "lr_schedule": str(args.lr_schedule), "skip_loss": float(args.skip_loss),
        "curriculum_steps": int(args.curriculum_steps),
        "curriculum_start_frac": float(args.curriculum_start_frac),
        "attention_mode": str(args.attention_mode), "attn_out_threshold": float(args.attn_out_threshold),
        "local_context": bool(args.local_context), "freeze_backbone": bool(args.freeze_backbone),
        "logit_scale": float(args.logit_scale), "reset_neurons": bool(args.reset_neurons),
        "disable_local_w": bool(args.disable_local_w),
        "attn_power": float(args.attn_power),
        "trsg": bool(args.trsg), "residual_centering": bool(args.residual_centering),
        "surrogate": str(model.cfg.get("surrogate", args.surrogate)),
        "surrogate_kappa": float(args.surrogate_kappa),
        "surrogate_width": float(args.surrogate_width),
        "mp_init": bool(args.mp_init), "mp_momentum": float(args.mp_momentum),
        "neuron_init_spread": float(args.neuron_init_spread),
        "homeostasis": bool(args.homeostasis), "homeo_target": float(args.homeo_target),
        "homeo_beta": float(args.homeo_beta), "homeo_clip": float(args.homeo_clip),
        "aux_ce_weight": float(args.aux_ce_weight), "aux_ce_decay": float(args.aux_ce_decay),
        "branch_norm": bool(args.branch_norm), "branch_gain_init": float(args.branch_gain_init),
        "nat_comp": bool(args.nat_comp),
        "grad_skip_norm": float(args.grad_skip_norm),
        "freeze_neuron_params": bool(args.freeze_neuron_params),
        "param_clip_norm": float(args.param_clip_norm),
        "weights": str(args.weights), "resume": str(args.resume or ""),
        "teacher": str(args.teacher or ""), "kd_alpha": float(args.kd_alpha),
        "kd_temp": float(args.kd_temp), "ema_decay": float(args.ema_decay),
        "feat_alpha": float(args.feat_alpha), "feat_layers": str(args.feat_layers),
        "relational_alpha": float(args.relational_alpha), "relational_max_tokens": int(args.relational_max_tokens),
        "kd_topk": int(args.kd_topk), "anchor_alpha": float(args.anchor_alpha),
        "spike_reg_alpha": float(args.spike_reg_alpha), "onpolicy_alpha": float(args.onpolicy_alpha),
        "onpolicy_start": int(args.onpolicy_start), "baseline_val_loss": float(args.baseline_val_loss),
        "anchor_temp": float(args.anchor_temp),
        "best_val_loss": None, "val": None, "elapsed_s": 0.0, "skipped": 0,
        "tokens_seen": 0, "supervised_tokens_seen": 0,
    }
    if is_main:
        write_json(out_dir / "progress.json", progress)
        copy_to_drive(out_dir / "progress.json", drive_dir)

    running_loss = []
    best_val = float(args.baseline_val_loss) if float(args.baseline_val_loss) > 0.0 else float("inf")
    last_val = None
    peak_mem_mb = 0.0
    skipped = 0
    grad_skipped = 0
    stopped_early = False
    tokens_seen = 0
    supervised_tokens_seen = 0

    def ckpt_meta(step_i: int, val_obj: dict | None) -> dict:
        return {
            "trained": True, "kind": "amika_spiking_transformer_80m_colab",
            "steps": int(step_i), "steps_total": int(args.steps),
            "trained_on_real_corpus": True, "data_tokens": data_stats["tokens"],
            "val_loss": (val_obj or {}).get("val_loss"),
            "val_token_acc": (val_obj or {}).get("val_token_acc"),
            "weights_initialized_from": str(init_source),
            "honesty": "80M LIF 在真实 82M token 语料上的分步继续训练；未通过全部门禁前不替换线上模型。",
        }

    aux_weight = float(args.aux_ce_weight)
    anchor_alpha = float(args.anchor_alpha)
    spike_reg_alpha = float(args.spike_reg_alpha)
    onpolicy_alpha = float(args.onpolicy_alpha)
    relational_alpha = float(args.relational_alpha)
    relational_max_tokens = int(args.relational_max_tokens)
    ref_model = None
    if anchor_alpha > 0.0 or spike_reg_alpha > 0.0:
        import copy as _copy
        ref_model = _copy.deepcopy(model)
        for p_ in ref_model.parameters():
            p_.requires_grad_(False)
        ref_model.eval()
    def _kd_from_logits(slog_flat, tlog_flat):
        Tk_ = float(args.kd_temp)
        ktk = int(args.kd_topk)
        if ktk > 0:
            tp = F.softmax(tlog_flat / Tk_, dim=-1)
            kk_ = min(ktk, tp.shape[-1])
            tv_, ti_ = tp.topk(kk_, dim=-1)
            tv_ = tv_ / tv_.sum(dim=-1, keepdim=True).clamp_min(1e-9)
            st_ = F.log_softmax(slog_flat.gather(1, ti_) / Tk_, dim=-1)
            return (tv_ * (torch.log(tv_.clamp_min(1e-9)) - st_)).sum(dim=-1).mean() * (Tk_ * Tk_)
        return F.kl_div(F.log_softmax(slog_flat / Tk_, dim=-1),
                        F.softmax(tlog_flat / Tk_, dim=-1),
                        reduction="batchmean") * (Tk_ * Tk_)

    feat_layers = []
    feat_all = False
    for tok in str(args.feat_layers).split(","):
        tok = tok.strip().lower()
        if tok == "all":
            feat_all = True
        elif tok:
            try:
                feat_layers.append(int(tok))
            except ValueError:
                pass
    aux_decay = float(args.aux_ce_decay)
    kd_alpha_base = float(args.kd_alpha)
    for step in range(start_step + 1, args.steps + 1):
        lr = lr_for(step - start_step - 1) * float(auto_adjuster.state.lr_scale)
        wd_now = float(args.weight_decay) * float(auto_adjuster.state.wd_scale)
        for g in opt.param_groups:
            g["lr"] = lr
            g["weight_decay"] = wd_now
        kd_alpha_eff = kd_alpha_base * float(auto_adjuster.state.kd_scale)
        rel_step = int(step - start_step)
        auto_frac = auto_adjuster.curriculum_fraction(step)
        if easy_order is not None and auto_frac is not None:
            pool_n = max(int(args.batch), int(round(len(easy_order) * auto_frac)))
            idx = rng.choice(easy_order[:pool_n], size=args.batch, replace=False)
        elif easy_order is not None and int(args.curriculum_steps) > 0 and rel_step <= int(args.curriculum_steps):
            start_frac = min(1.0, max(0.01, float(args.curriculum_start_frac)))
            frac = start_frac + (1.0 - start_frac) * (rel_step - 1) / max(1, int(args.curriculum_steps) - 1)
            pool_n = max(int(args.batch), int(round(len(easy_order) * frac)))
            idx = rng.choice(easy_order[:pool_n], size=args.batch, replace=False)
        else:
            idx = rng.choice(train_idx, size=args.batch, replace=False)
        x, y = make_batch(ids, tg, lens, idx, args.seq, rng,
                          avoid_empty=bool(args.avoid_empty_windows))
        x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
        opt.zero_grad(set_to_none=True)
        aux_list = []
        s_hidden = None
        use_feat = teacher is not None and (float(args.feat_alpha) > 0.0 or relational_alpha > 0.0)
        with torch.cuda.amp.autocast(enabled=(device.type == "cuda" and bool(args.amp)), dtype=torch.float16):
            if aux_weight > 0.0:
                logits, aux_list = model.forward_aux(x)
            elif use_feat:
                logits, s_hidden = model.forward_with_hidden(x)
            else:
                logits = model(x)
            flat = logits.reshape(-1, logits.shape[-1]).float()
            tgf = y.reshape(-1)
            m = tgf != -100
            s_rates = model.layer_spike_rates() if (spike_reg_alpha > 0.0 and ref_model is not None) else None
            loss = F.cross_entropy(flat[m], tgf[m])
            if aux_list:
                n_aux = len(aux_list)
                for ai, alog in enumerate(aux_list):
                    w = aux_weight * (aux_decay ** (n_aux - 1 - ai))
                    aflat = alog.reshape(-1, alog.shape[-1]).float()
                    loss = loss + w * F.cross_entropy(aflat[m], tgf[m])
            slog = flat[m]
            if teacher is not None:
                with torch.no_grad(), torch.autocast(device_type=device.type, enabled=False):
                    if use_feat:
                        tlogits, t_hidden = teacher.forward_with_hidden(x)
                    else:
                        tlogits = teacher(x)
                tlogits = tlogits.reshape(-1, tlogits.shape[-1]).float()[m]
                kd = _kd_from_logits(slog, tlogits)
                loss = loss + kd_alpha_eff * kd
                if use_feat:
                    mask2 = m.view(x.shape[0], x.shape[1])
                    feat_loss = logits.new_zeros(())
                    rel_loss = logits.new_zeros(())
                    n_used = 0
                    layer_ids = range(len(s_hidden)) if feat_all else feat_layers
                    for li in layer_ids:
                        if li < 0 or li >= len(s_hidden) or li >= len(t_hidden):
                            continue
                        sh_bt = s_hidden[li].float()
                        th_bt = t_hidden[li].float()
                        sh = sh_bt[mask2]
                        th = th_bt[mask2]
                        if sh.numel() == 0:
                            continue
                        if float(args.feat_alpha) > 0.0:
                            feat_loss = feat_loss + F.mse_loss(
                                F.normalize(sh, dim=-1), F.normalize(th, dim=-1))
                        if relational_alpha > 0.0:
                            rel_loss = rel_loss + relational_consistency_loss(
                                sh_bt, th_bt, token_mask=mask2, max_tokens=relational_max_tokens)
                        n_used += 1
                    if n_used:
                        if float(args.feat_alpha) > 0.0:
                            loss = loss + float(args.feat_alpha) * (feat_loss / n_used)
                        if relational_alpha > 0.0:
                            loss = loss + relational_alpha * (rel_loss / n_used)
            if ref_model is not None:
                with torch.no_grad(), torch.autocast(device_type=device.type, enabled=False):
                    rfull = ref_model(x)
                    r_rates = ref_model.layer_spike_rates() if spike_reg_alpha > 0.0 else None
                    rlogits = rfull.reshape(-1, logits.shape[-1]).float()[m] if anchor_alpha > 0.0 else None
                if anchor_alpha > 0.0:
                    Ta = float(args.anchor_temp)
                    anchor = F.kl_div(F.log_softmax(slog / Ta, dim=-1),
                                      F.log_softmax(rlogits / Ta, dim=-1),
                                      log_target=True, reduction="batchmean") * (Ta * Ta)
                    loss = loss + anchor_alpha * anchor
                if spike_reg_alpha > 0.0 and s_rates is not None and r_rates is not None:
                    n_r = min(len(s_rates), len(r_rates))
                    if n_r > 0:
                        sreg = sum(((s_rates[i] - r_rates[i].detach()) ** 2) for i in range(n_r)) / float(n_r)
                        loss = loss + spike_reg_alpha * sreg
            if onpolicy_alpha > 0.0 and teacher is not None:
                # 单步自生成前缀近似：保留开头语料前缀，其余位置用当前学生 argmax 预测替换，
                # 再让教师在这些前缀上监督学生；不是完整多步 rollout。
                with torch.no_grad():
                    pred = logits.detach().argmax(dim=-1)
                    x_on = x.clone()
                    k0 = max(1, min(int(args.onpolicy_start), x.shape[1] - 1))
                    if x.shape[1] > k0:
                        x_on[:, k0:] = pred[:, k0 - 1:-1]
                    with torch.autocast(device_type=device.type, enabled=False):
                        t_on = teacher(x_on).reshape(-1, logits.shape[-1]).float()[m]
                s_on = model(x_on).reshape(-1, logits.shape[-1]).float()[m]
                kd_on = _kd_from_logits(s_on, t_on)
                loss = loss + onpolicy_alpha * kd_on
        loss_v = float(loss.item())
        step_targets = int(m.sum().item())
        tokens_seen += int(x.numel()) * world_size
        bad_loss = (not math.isfinite(loss_v)) or (args.skip_loss > 0 and loss_v > args.skip_loss)
        if use_ddp:
            bad_t = torch.tensor([1 if bad_loss else 0], device=device, dtype=torch.int32)
            dist.all_reduce(bad_t, op=dist.ReduceOp.MAX)
            bad_loss = bool(bad_t.item() > 0)
        if bad_loss:
            opt.zero_grad(set_to_none=True)
            skipped += 1
            if is_main:
                progress["skipped"] = skipped
                print(f"[{now()}] SKIP step {step} bad/high loss={loss_v:.4f} (skipped={skipped})", flush=True)
            continue
        scaler.scale(loss).backward()
        if use_ddp:
            for p_ in model.parameters():
                if p_.grad is not None:
                    dist.all_reduce(p_.grad, op=dist.ReduceOp.SUM)
                    p_.grad.div_(float(world_size))
        scaler.unscale_(opt)
        gnorm_w, gnorm_n = grad_component_norms(model)
        if bool(args.nat_comp):
            apply_nat_comp(model)
        clipped_params = clip_per_param(model, float(args.param_clip_norm))
        gnorm = float(torch.nn.utils.clip_grad_norm_(model.parameters(), args.grad_clip))
        step_applied = True
        if float(args.grad_skip_norm) > 0.0 and gnorm > float(args.grad_skip_norm):
            opt.zero_grad(set_to_none=True)
            if scaler.is_enabled():
                scaler.update()
            grad_skipped += 1
            step_applied = False
            print(f"[{now()}] SKIP_GRAD step {step} gnorm={gnorm:.3f} > {args.grad_skip_norm:.3f} (grad_skipped={grad_skipped})", flush=True)
        else:
            scaler.step(opt)
            scaler.update()
            if ema_params is not None:
                d = min(ema_decay, (1.0 + step) / (10.0 + step))
                with torch.no_grad():
                    for k, p in model.named_parameters():
                        if k in ema_params:
                            ema_params[k].mul_(d).add_(p.detach(), alpha=1.0 - d)
            running_loss.append(loss_v)
            supervised_tokens_seen += step_targets
        if device.type == "cuda":
            peak_mem_mb = max(peak_mem_mb, torch.cuda.max_memory_allocated() / 1024 / 1024)
        elapsed = time.time() - t0
        if is_main:
            progress.update(step=step, elapsed_s=round(elapsed, 2), lr=round(lr, 8),
                            last_loss=round(loss_v, 4), grad_norm=round(gnorm, 4),
                            grad_norm_weights=round(gnorm_w, 4), grad_norm_neuron=round(gnorm_n, 4),
                            clipped_params=int(clipped_params),
                            grad_skipped=grad_skipped, last_step_applied=bool(step_applied),
                            peak_mem_mb=round(peak_mem_mb, 1),
                            step_time_s=round(elapsed / max(1, step - start_step), 3),
                            tokens_seen=int(tokens_seen),
                            supervised_tokens_seen=int(supervised_tokens_seen))
        if is_main and (step == start_step + 1 or step % args.log_every == 0):
            avg_loss = float(np.mean(running_loss[-args.log_every:])) if running_loss else float("nan")
            tag = "SKIP" if not step_applied else "OK"
            print(f"[{now()}] step {step}/{args.steps} [{tag}] loss={loss_v:.4f} avg={avg_loss:.4f} gnorm={gnorm:.3f} gW={gnorm_w:.3f} gN={gnorm_n:.3f} grad_skipped={grad_skipped} lr={lr:.6f} elapsed={elapsed:.1f}s mem={peak_mem_mb:.0f}MB", flush=True)
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"step": step, "loss": round(loss_v, 4), "avg_loss": round(avg_loss, 4),
                                    "grad_norm": round(gnorm, 4),
                                    "grad_norm_weights": round(gnorm_w, 4),
                                    "grad_norm_neuron": round(gnorm_n, 4),
                                    "clipped_params": int(clipped_params),
                                    "grad_skipped": grad_skipped, "step_applied": bool(step_applied),
                                    "lr": lr, "elapsed_s": round(elapsed, 2),
                                    "peak_mem_mb": round(peak_mem_mb, 1),
                                    "tokens_seen": int(tokens_seen),
                                    "supervised_tokens_seen": int(supervised_tokens_seen)}) + "\n")
            write_json(out_dir / "progress.json", progress)
            if step % 10 == 0 or step == start_step + 1:
                copy_to_drive(out_dir / "progress.json", drive_dir)
                copy_to_drive(log_path, drive_dir)

        do_eval = (step % args.eval_every == 0) or (step == args.steps)
        if do_eval and is_main:
            val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
            _ = model(torch.zeros((1, 8), dtype=torch.long, device=device))
            spikes = model.spike_stats()
            val.update(spikes)
            last_val = val
            progress["val"] = val
            prev_best = best_val
            if val["val_loss"] < best_val:
                best_val = val["val_loss"]
                best = out_dir / "best_lif_80m.npz"
                model.export_npz(best, extra_meta=ckpt_meta(step, val))
                copy_to_drive(best, drive_dir)
                print(f"[{now()}] new best step={step} val_loss={best_val:.4f} saved={best}", flush=True)
            progress["best_val_loss"] = best_val
            print(f"[{now()}] EVAL step {step} val_loss={val['val_loss']:.4f} acc={val['val_token_acc']:.4f} "
                  f"bits/tok={val['val_bits_per_token']:.3f} tokens={val['val_tokens']} windows={val['val_windows']} "
                  f"spike_rate={val['mean_firing_rate']:.4f}", flush=True)
            if auto_cfg.enabled:
                train_recent = float(np.mean(running_loss[-50:])) if running_loss else None
                ev = auto_adjuster.on_eval(step, val, train_recent, kd_enabled=(teacher is not None))
                progress["auto_adjust"] = {
                    "lr_scale": round(float(auto_adjuster.state.lr_scale), 5),
                    "kd_scale": round(float(auto_adjuster.state.kd_scale), 5),
                    "wd_scale": round(float(auto_adjuster.state.wd_scale), 5),
                    "no_improve": int(auto_adjuster.state.no_improve),
                    "best_acc": round(float(auto_adjuster.state.best_acc), 6),
                    "last_event": ev,
                }
                write_json(out_dir / "auto_adjust.json", auto_adjuster.to_dict())
                copy_to_drive(out_dir / "auto_adjust.json", drive_dir)
                if ev.get("mode") not in ("keep", "disabled"):
                    print(f"[{now()}] AUTO_ADJUST step={step} mode={ev.get('mode')} reason={ev.get('reason')} "
                          f"lr_scale={auto_adjuster.state.lr_scale:.4f} kd_scale={auto_adjuster.state.kd_scale:.4f} "
                          f"wd_scale={auto_adjuster.state.wd_scale:.4f} "
                          f"curriculum_until={auto_adjuster.state.curriculum_restart_until}", flush=True)
            if (args.stop_loss_ratio > 0 and math.isfinite(prev_best) and prev_best > 0
                    and val["val_loss"] > prev_best * float(args.stop_loss_ratio)):
                stopped_early = True
                progress["stopped_early"] = True
                print(f"[{now()}] STOP_LOSS_RATIO val={val['val_loss']:.4f} > best={prev_best:.4f}*{args.stop_loss_ratio}", flush=True)
                break

        if do_eval and auto_cfg.enabled and use_ddp:
            _as = auto_adjuster.state
            _vals = [float(_as.lr_scale), float(_as.kd_scale), float(_as.wd_scale),
                     float(_as.best_acc), float(_as.no_improve), float(_as.curriculum_restart_start),
                     float(_as.curriculum_restart_until), float(_as.evals), float(_as.last_step)]
            _t = torch.tensor(_vals if is_main else [0.0] * len(_vals), device=device, dtype=torch.float64)
            dist.broadcast(_t, src=0)
            if not is_main:
                _as.lr_scale = float(_t[0]); _as.kd_scale = float(_t[1]); _as.wd_scale = float(_t[2])
                _as.best_acc = float(_t[3]); _as.no_improve = int(_t[4])
                _as.curriculum_restart_start = int(_t[5]); _as.curriculum_restart_until = int(_t[6])
                _as.evals = int(_t[7]); _as.last_step = int(_t[8])

        do_save = (step % args.save_every == 0) or (step == args.steps)
        if do_save and is_main:
            latest = out_dir / "latest_lif_80m.npz"
            model.export_npz(latest, extra_meta=ckpt_meta(step, last_val))
            copy_to_drive(latest, drive_dir)
            state = {"step": step, "optimizer": opt.state_dict(), "scaler": scaler.state_dict(),
                     "args": vars(args), "best_val": best_val,
                     "auto_adjust": auto_adjuster.state_dict()}
            torch.save(state, out_dir / "train_state.pt")
            copy_to_drive(out_dir / "train_state.pt", drive_dir)
            progress["checkpoint"] = str(latest)
            progress["last_save_step"] = int(step)
            write_json(out_dir / "progress.json", progress)
            copy_to_drive(out_dir / "progress.json", drive_dir)
            print(f"[{now()}] saved checkpoint step={step} bytes={latest.stat().st_size}", flush=True)

    if is_main:
        # Final eval + gate report
        if last_val is None:
            val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
            _ = model(torch.zeros((1, 8), dtype=torch.long, device=device))
            val.update(model.spike_stats())
            last_val = val
        ema_val = None
        if ema_params is not None:
            backup = {k: p.detach().clone() for k, p in model.named_parameters() if k in ema_params}
            with torch.no_grad():
                for k, p in model.named_parameters():
                    if k in ema_params:
                        p.copy_(ema_params[k])
            model.eval()
            ema_val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
            _ = model(torch.zeros((1, 8), dtype=torch.long, device=device))
            ema_val.update(model.spike_stats())
            ema_val["ema_decay"] = float(ema_decay)
            ema_path = out_dir / "best_ema_lif_80m.npz"
            model.export_npz(ema_path, extra_meta=ckpt_meta(args.steps, ema_val))
            copy_to_drive(ema_path, drive_dir)
            with torch.no_grad():
                for k, p in model.named_parameters():
                    if k in backup:
                        p.copy_(backup[k])
            model.train()
            print(f"[{now()}] EMA_EVAL val_loss={ema_val['val_loss']:.4f} acc={ema_val['val_token_acc']:.4f} "
                  f"saved={ema_path}", flush=True)
        selected_final = "raw"
        final_val = last_val
        if ema_val is not None and ema_val["val_loss"] < last_val["val_loss"]:
            selected_final = "ema"
            final_val = ema_val
        gate_pass = bool(final_val["val_token_acc"] >= args.gate_acc and final_val["mean_firing_rate"] > 0.0)
        elapsed = time.time() - t0
        report = {
            "ok": True, "kind": "amika_spiking_transformer_80m_colab_train",
            "device": str(device), "gpu": gpu_name,
            "params": n_params, "lif_layers": n_lif,
            "steps_run": int(args.steps - start_step), "steps_total_target": int(args.steps),
            "start_step": int(start_step), "stopped_early": bool(stopped_early),
            "skipped_steps": int(skipped), "grad_skipped_steps": int(grad_skipped),
            "grad_skip_norm": float(args.grad_skip_norm),
            "freeze_neuron_params": bool(args.freeze_neuron_params),
            "param_clip_norm": float(args.param_clip_norm),
            "lr_schedule": str(args.lr_schedule), "wsd_decay_frac": float(args.wsd_decay_frac),
            "curriculum_steps": int(args.curriculum_steps),
            "curriculum_start_frac": float(args.curriculum_start_frac),
            "attention_mode": str(args.attention_mode), "attn_out_threshold": float(args.attn_out_threshold),
            "local_context": bool(args.local_context), "freeze_backbone": bool(args.freeze_backbone),
            "logit_scale": float(args.logit_scale), "reset_neurons": bool(args.reset_neurons),
            "disable_local_w": bool(args.disable_local_w),
            "attn_power": float(args.attn_power),
            "skip_loss": float(args.skip_loss), "stop_loss_ratio": float(args.stop_loss_ratio),
            "batch": int(args.batch), "seq": int(args.seq), "amp": bool(args.amp),
            "trsg": bool(args.trsg), "residual_centering": bool(args.residual_centering),
            "surrogate": str(model.cfg.get("surrogate", args.surrogate)),
            "surrogate_kappa": float(args.surrogate_kappa),
            "surrogate_width": float(args.surrogate_width),
            "mp_init": bool(args.mp_init), "mp_momentum": float(args.mp_momentum),
            "neuron_init_spread": float(args.neuron_init_spread),
            "homeostasis": bool(args.homeostasis), "homeo_target": float(args.homeo_target),
            "homeo_beta": float(args.homeo_beta), "homeo_clip": float(args.homeo_clip),
            "aux_ce_weight": float(args.aux_ce_weight), "aux_ce_decay": float(args.aux_ce_decay),
            "avoid_empty_windows": bool(args.avoid_empty_windows),
            "branch_norm": bool(args.branch_norm), "branch_gain_init": float(args.branch_gain_init),
            "nat_comp": bool(args.nat_comp),
            "tokens_seen": int(tokens_seen),
            "supervised_tokens_seen": int(supervised_tokens_seen),
            "elapsed_s": round(elapsed, 2), "peak_mem_mb": round(peak_mem_mb, 1),
            "train_loss_first": round(float(running_loss[0]), 4) if running_loss else None,
            "train_loss_last": round(float(running_loss[-1]), 4) if running_loss else None,
            "train_loss_last20_mean": round(float(np.mean(running_loss[-20:])), 4) if running_loss else None,
            "best_val_loss": (None if not math.isfinite(best_val) else round(float(best_val), 6)),
            "val": last_val,
            "ema_val": ema_val,
            "selected_final": selected_final,
            "teacher": str(args.teacher or ""),
            "kd_alpha": float(args.kd_alpha), "kd_temp": float(args.kd_temp),
            "feat_alpha": float(args.feat_alpha), "feat_layers": str(args.feat_layers),
            "relational_alpha": float(args.relational_alpha), "relational_max_tokens": int(args.relational_max_tokens),
            "kd_topk": int(args.kd_topk), "anchor_alpha": float(args.anchor_alpha),
            "spike_reg_alpha": float(args.spike_reg_alpha), "onpolicy_alpha": float(args.onpolicy_alpha),
            "onpolicy_start": int(args.onpolicy_start), "baseline_val_loss": float(args.baseline_val_loss),
            "anchor_temp": float(args.anchor_temp),
            "ema_decay": float(args.ema_decay),
            "auto_adjust": {
                "enabled": bool(auto_cfg.enabled),
                "final_lr_scale": round(float(auto_adjuster.state.lr_scale), 5),
                "final_kd_scale": round(float(auto_adjuster.state.kd_scale), 5),
                "final_wd_scale": round(float(auto_adjuster.state.wd_scale), 5),
                "best_acc": round(float(auto_adjuster.state.best_acc), 6),
                "evals": int(auto_adjuster.state.evals),
                "events": auto_adjuster.state.events[-50:],
                "config": {
                    "patience": int(args.auto_patience),
                    "lr_up": float(args.auto_lr_up), "lr_down": float(args.auto_lr_down),
                    "max_lr_scale": float(args.auto_max_lr_scale),
                    "curriculum_restart_steps": int(args.auto_curriculum_restart),
                },
            },
            "gate_acc_threshold": float(args.gate_acc),
            "gate_pass": gate_pass,
        "ddp": bool(use_ddp), "world_size": int(world_size), "rank_device": str(device),
            "weights_initialized_from": str(init_source),
            "data": data_stats,
            "out_dir": str(out_dir), "drive_dir": str(drive_dir or ""),
            "honesty": "这是 80M SpikingLM 在真实 v4 语料上的 Colab GPU 继续训练与落盘；通过门禁前不能替换线上模型，也不能把本检查点当作全量训练完成。",
        }
        write_json(out_dir / "training_report.json", report)
        copy_to_drive(out_dir / "training_report.json", drive_dir)
        write_json(out_dir / "auto_adjust.json", auto_adjuster.to_dict())
        copy_to_drive(out_dir / "auto_adjust.json", drive_dir)
        progress["status"] = "completed"
        progress["finished"] = now()
        progress["gate_pass"] = gate_pass
        write_json(out_dir / "progress.json", progress)
        copy_to_drive(out_dir / "progress.json", drive_dir)
        print("LIF80M_TRAIN", json.dumps(report, ensure_ascii=False), flush=True)
    if use_ddp:
        dist.barrier()
        dist.destroy_process_group()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
