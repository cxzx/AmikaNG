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
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.spiking_transformer import SpikingLM  # noqa: E402
from experiments.continuous_ref import ContinuousLM  # noqa: E402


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
            logits = model(xt)
            flat = logits.reshape(-1, logits.shape[-1]).float()
            tgf = yt.reshape(-1)
            m = tgf != -100
            if int(m.sum()) == 0:
                continue
            sel = flat[m]
            tsel = tgf[m]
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
    ap.add_argument("--skip-loss", type=float, default=0.0)
    ap.add_argument("--stop-loss-ratio", type=float, default=0.0)
    ap.add_argument("--gate-acc", type=float, default=0.80)
    ap.add_argument("--attention-mode", default="coact", choices=["coact", "sdsa"])
    ap.add_argument("--attn-threshold", type=float, default=12.0)
    ap.add_argument("--teacher", default="")
    ap.add_argument("--kd-alpha", type=float, default=0.0)
    ap.add_argument("--kd-temp", type=float, default=2.0)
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
    ap.add_argument("--residual-centering", type=int, default=0)
    ap.add_argument("--branch-norm", type=int, default=0)
    ap.add_argument("--branch-gain-init", type=float, default=0.5)
    ap.add_argument("--nat-comp", type=int, default=0)
    ap.add_argument("--grad-skip-norm", type=float, default=0.0)
    ap.add_argument("--freeze-neuron-params", type=int, default=0)
    ap.add_argument("--param-clip-norm", type=float, default=0.0)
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

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    gpu_name = torch.cuda.get_device_name(0) if device.type == "cuda" else "cpu"
    print(f"[{now()}] device={device} gpu={gpu_name}", flush=True)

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
        trsg=bool(args.trsg), residual_centering=bool(args.residual_centering),
        branch_norm=bool(args.branch_norm), branch_gain_init=float(args.branch_gain_init),
        surrogate_kappa=float(args.surrogate_kappa),
        surrogate_width=float(args.surrogate_width),
        mp_init=bool(args.mp_init), mp_momentum=float(args.mp_momentum),
        neuron_init_spread=float(args.neuron_init_spread),
        neuron_init_seed=int(args.neuron_init_seed))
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
    n_params = int(sum(p.numel() for p in model.parameters()))
    n_lif = int(sum(1 for m in model.modules() if hasattr(m, "last_rate") and hasattr(m, "logit_decay")))
    print(f"[{now()}] model params={n_params} lif_layers={n_lif} init={init_source}", flush=True)

    teacher = None
    if args.teacher and args.kd_alpha > 0.0:
        teacher = ContinuousLM.from_npz(args.teacher).to(device).eval()
        for p in teacher.parameters():
            p.requires_grad_(False)
        print(f"[{now()}] teacher={args.teacher} kd_alpha={args.kd_alpha} kd_temp={args.kd_temp}", flush=True)

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay, betas=(0.9, 0.95))
    scaler = torch.cuda.amp.GradScaler(enabled=(device.type == "cuda" and bool(args.amp)))
    if resume_state is not None and bool(args.load_optimizer):
        try:
            opt.load_state_dict(resume_state["optimizer"])
            if scaler.is_enabled() and resume_state.get("scaler") is not None:
                scaler.load_state_dict(resume_state["scaler"])
            print(f"[{now()}] restored optimizer/scaler state step={start_step}", flush=True)
        except Exception as exc:
            print(f"[{now()}] WARN could not restore optimizer state: {exc}", flush=True)

    steps_this_run = max(1, int(args.steps) - int(start_step))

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
        """NeuronSpark 式自然梯度补偿：把脉冲参数梯度转换到 decay/threshold 空间。"""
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
        "trsg": bool(args.trsg), "residual_centering": bool(args.residual_centering),
        "surrogate": str(model.cfg.get("surrogate", args.surrogate)),
        "surrogate_kappa": float(args.surrogate_kappa),
        "surrogate_width": float(args.surrogate_width),
        "mp_init": bool(args.mp_init), "mp_momentum": float(args.mp_momentum),
        "neuron_init_spread": float(args.neuron_init_spread),
        "aux_ce_weight": float(args.aux_ce_weight), "aux_ce_decay": float(args.aux_ce_decay),
        "branch_norm": bool(args.branch_norm), "branch_gain_init": float(args.branch_gain_init),
        "nat_comp": bool(args.nat_comp),
        "grad_skip_norm": float(args.grad_skip_norm),
        "freeze_neuron_params": bool(args.freeze_neuron_params),
        "param_clip_norm": float(args.param_clip_norm),
        "weights": str(args.weights), "resume": str(args.resume or ""),
        "best_val_loss": None, "val": None, "elapsed_s": 0.0, "skipped": 0,
        "tokens_seen": 0, "supervised_tokens_seen": 0,
    }
    write_json(out_dir / "progress.json", progress)
    copy_to_drive(out_dir / "progress.json", drive_dir)

    running_loss = []
    best_val = float("inf")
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
    aux_decay = float(args.aux_ce_decay)
    for step in range(start_step + 1, args.steps + 1):
        lr = lr_for(step - start_step - 1)
        for g in opt.param_groups:
            g["lr"] = lr
        idx = rng.choice(train_idx, size=args.batch, replace=False)
        x, y = make_batch(ids, tg, lens, idx, args.seq, rng,
                          avoid_empty=bool(args.avoid_empty_windows))
        x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
        opt.zero_grad(set_to_none=True)
        aux_list = []
        with torch.cuda.amp.autocast(enabled=(device.type == "cuda" and bool(args.amp)), dtype=torch.float16):
            if aux_weight > 0.0:
                logits, aux_list = model.forward_aux(x)
            else:
                logits = model(x)
            flat = logits.reshape(-1, logits.shape[-1]).float()
            tgf = y.reshape(-1)
            m = tgf != -100
            loss = F.cross_entropy(flat[m], tgf[m])
            if aux_list:
                n_aux = len(aux_list)
                for ai, alog in enumerate(aux_list):
                    w = aux_weight * (aux_decay ** (n_aux - 1 - ai))
                    aflat = alog.reshape(-1, alog.shape[-1]).float()
                    loss = loss + w * F.cross_entropy(aflat[m], tgf[m])
            if teacher is not None:
                with torch.no_grad(), torch.autocast(device_type=device.type, enabled=False):
                    tlogits = teacher(x)
                tlogits = tlogits.reshape(-1, tlogits.shape[-1]).float()[m]
                slog = flat[m]
                Tk = float(args.kd_temp)
                kd = F.kl_div(F.log_softmax(slog / Tk, dim=-1),
                              F.softmax(tlogits / Tk, dim=-1),
                              reduction="batchmean") * (Tk * Tk)
                loss = loss + float(args.kd_alpha) * kd
        loss_v = float(loss.item())
        step_targets = int(m.sum().item())
        tokens_seen += int(x.numel())
        if (not math.isfinite(loss_v)) or (args.skip_loss > 0 and loss_v > args.skip_loss):
            opt.zero_grad(set_to_none=True)
            skipped += 1
            progress["skipped"] = skipped
            print(f"[{now()}] SKIP step {step} bad/high loss={loss_v:.4f} (skipped={skipped})", flush=True)
            continue
        scaler.scale(loss).backward()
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
            running_loss.append(loss_v)
            supervised_tokens_seen += step_targets
        if device.type == "cuda":
            peak_mem_mb = max(peak_mem_mb, torch.cuda.max_memory_allocated() / 1024 / 1024)
        elapsed = time.time() - t0
        progress.update(step=step, elapsed_s=round(elapsed, 2), lr=round(lr, 8),
                        last_loss=round(loss_v, 4), grad_norm=round(gnorm, 4),
                        grad_norm_weights=round(gnorm_w, 4), grad_norm_neuron=round(gnorm_n, 4),
                        clipped_params=int(clipped_params),
                        grad_skipped=grad_skipped, last_step_applied=bool(step_applied),
                        peak_mem_mb=round(peak_mem_mb, 1),
                        step_time_s=round(elapsed / max(1, step - start_step), 3),
                        tokens_seen=int(tokens_seen),
                        supervised_tokens_seen=int(supervised_tokens_seen))
        if step == start_step + 1 or step % args.log_every == 0:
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
        if do_eval:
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
            if (args.stop_loss_ratio > 0 and math.isfinite(prev_best) and prev_best > 0
                    and val["val_loss"] > prev_best * float(args.stop_loss_ratio)):
                stopped_early = True
                progress["stopped_early"] = True
                print(f"[{now()}] STOP_LOSS_RATIO val={val['val_loss']:.4f} > best={prev_best:.4f}*{args.stop_loss_ratio}", flush=True)
                break

        do_save = (step % args.save_every == 0) or (step == args.steps)
        if do_save:
            latest = out_dir / "latest_lif_80m.npz"
            model.export_npz(latest, extra_meta=ckpt_meta(step, last_val))
            copy_to_drive(latest, drive_dir)
            state = {"step": step, "optimizer": opt.state_dict(), "scaler": scaler.state_dict(),
                     "args": vars(args), "best_val": best_val}
            torch.save(state, out_dir / "train_state.pt")
            copy_to_drive(out_dir / "train_state.pt", drive_dir)
            progress["checkpoint"] = str(latest)
            progress["last_save_step"] = int(step)
            write_json(out_dir / "progress.json", progress)
            copy_to_drive(out_dir / "progress.json", drive_dir)
            print(f"[{now()}] saved checkpoint step={step} bytes={latest.stat().st_size}", flush=True)

    # Final eval + gate report
    if last_val is None:
        val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
        _ = model(torch.zeros((1, 8), dtype=torch.long, device=device))
        val.update(model.spike_stats())
        last_val = val
    gate_pass = bool(last_val["val_token_acc"] >= args.gate_acc and last_val["mean_firing_rate"] > 0.0)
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
        "skip_loss": float(args.skip_loss), "stop_loss_ratio": float(args.stop_loss_ratio),
        "batch": int(args.batch), "seq": int(args.seq), "amp": bool(args.amp),
        "trsg": bool(args.trsg), "residual_centering": bool(args.residual_centering),
        "surrogate": str(model.cfg.get("surrogate", args.surrogate)),
        "surrogate_kappa": float(args.surrogate_kappa),
        "surrogate_width": float(args.surrogate_width),
        "mp_init": bool(args.mp_init), "mp_momentum": float(args.mp_momentum),
        "neuron_init_spread": float(args.neuron_init_spread),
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
        "gate_acc_threshold": float(args.gate_acc),
        "gate_pass": gate_pass,
        "weights_initialized_from": str(init_source),
        "data": data_stats,
        "out_dir": str(out_dir), "drive_dir": str(drive_dir or ""),
        "honesty": "这是 80M SpikingLM 在真实 v4 语料上的 Colab GPU 继续训练与落盘；通过门禁前不能替换线上模型，也不能把本检查点当作全量训练完成。",
    }
    write_json(out_dir / "training_report.json", report)
    copy_to_drive(out_dir / "training_report.json", drive_dir)
    progress["status"] = "completed"
    progress["finished"] = now()
    progress["gate_pass"] = gate_pass
    write_json(out_dir / "progress.json", progress)
    copy_to_drive(out_dir / "progress.json", drive_dir)
    print("LIF80M_TRAIN", json.dumps(report, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
