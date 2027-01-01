#!/usr/bin/env python3
"""青龙（精神元多模态模型）大规模阶段 FSDP FULL_SHARD 训练器。

用于 2B / 3.5B 级别的 LIF 骨架继续训练：使用 PyTorch FSDP FULL_SHARD（等价 ZeRO-3）
把参数/梯度/优化器状态切分到多卡，避免单卡 DDP 显存爆炸。当前自动编排器在没有
2×80GB 等真实硬件时会停在 waiting_hardware，不会用免费 T4 冒充该阶段训练。

用法（多卡示例）：
  torchrun --standalone --nproc_per_node=2 scripts/train_spiking_scaled_fsdp.py \
    --weights start_3_5b_lif.npz --data multilingual_data_v3.npz \
    --teacher teacher_v4_7800.npz --out-dir /path/out \
    --start-step 0 --steps 1400 --batch 1 --seq 256 --lr 8e-7 --min-lr 2e-7 ...
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
import torch.nn.functional as F
from torch.distributed.fsdp import FullyShardedDataParallel as FSDP
from torch.distributed.fsdp import FullStateDictConfig, ShardingStrategy, StateDictType

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.spiking_transformer import SpikingLM  # noqa: E402
from experiments.continuous_ref import ContinuousLM  # noqa: E402
from scripts.train_spiking_80m_colab import evaluate, lr_at, make_batch  # noqa: E402

LIF_ROLES = ("qkv", "q", "k", "v", "attn", "ff")


def _strip_fsdp_prefix(name: str) -> str:
    for pref in ("_fsdp_wrapped_module.", "module.", "_checkpoint_wrapped_module."):
        while name.startswith(pref):
            name = name[len(pref):]
    return name


def export_state_dict_to_npz(state_dict: dict, cfg: dict, path: str | Path,
                             extra_meta: dict | None = None) -> str:
    """把（已去分片的）PyTorch state_dict 转回 SpikingLM 的 npz 导出格式。"""
    sd = {_strip_fsdp_prefix(k): v for k, v in state_dict.items()}
    def arr(name: str) -> np.ndarray:
        t = sd[name]
        if hasattr(t, "detach"):
            t = t.detach().cpu().float().numpy()
        return np.ascontiguousarray(np.asarray(t, dtype=np.float32))
    p: dict = {}
    V = int(cfg.get("vocab_size", cfg.get("V", 860)))
    d = int(cfg.get("d_model", cfg.get("d", 768)))
    L = int(cfg.get("n_layers", cfg.get("L", 12)))
    h = int(cfg.get("n_heads", cfg.get("heads", 12)))
    p["wte"] = arr("wte.weight")
    for i in range(L):
        b = f"blocks.{i}."
        p[f"l{i}.ln1"] = arr(b + "ln1.weight")
        p[f"l{i}.wq"] = np.ascontiguousarray(arr(b + "wq.weight").T)
        p[f"l{i}.wk"] = np.ascontiguousarray(arr(b + "wk.weight").T)
        p[f"l{i}.wv"] = np.ascontiguousarray(arr(b + "wv.weight").T)
        p[f"l{i}.wo"] = np.ascontiguousarray(arr(b + "wo.weight").T)
        p[f"l{i}.ln2"] = arr(b + "ln2.weight")
        p[f"l{i}.w1"] = np.ascontiguousarray(arr(b + "w1.weight").T)
        p[f"l{i}.wg"] = np.ascontiguousarray(arr(b + "wg.weight").T)
        p[f"l{i}.w2"] = np.ascontiguousarray(arr(b + "w2.weight").T)
        for role in LIF_ROLES:
            for suffix in ("logit_decay", "log_threshold", "mp_mean", "homeo_log_scale"):
                key = f"{b}spike_{role}.{suffix}"
                if key in sd:
                    p[f"l{i}.lif.{role}.{suffix}"] = np.array(float(arr(key).reshape(-1)[0]), dtype=np.float32)
        for gk in ("branch_gain1", "branch_gain2"):
            if b + gk in sd:
                p[f"l{i}.{gk}"] = np.array(float(arr(b + gk).reshape(-1)[0]), dtype=np.float32)
    if "lnf.weight" in sd:
        p["ln_f"] = arr("lnf.weight")
    elif "ln_f.weight" in sd:
        p["ln_f"] = arr("ln_f.weight")
    if "local_w.weight" in sd:
        p["local.w"] = np.ascontiguousarray(arr("local_w.weight").T)
        p["local.ln"] = arr("local_ln.weight")
        p["local.tok_w"] = arr("local_tok.weight")
        p["local.tok_b"] = arr("local_tok.bias")
    meta = dict(cfg)
    meta["vocab_size"] = V; meta["d_model"] = d; meta["n_layers"] = L; meta["n_heads"] = h
    meta["n_kv_heads"] = max(1, h // 2)
    if extra_meta:
        meta.update(extra_meta)
    p["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(str(out), **p)
    return str(out)


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def write_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--teacher", default="")
    ap.add_argument("--kd-alpha", type=float, default=0.0)
    ap.add_argument("--kd-temp", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--start-step", type=int, default=-1)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--seq", type=int, default=256)
    ap.add_argument("--eval-seq", type=int, default=256)
    ap.add_argument("--eval-batch", type=int, default=1)
    ap.add_argument("--eval-batches", type=int, default=16)
    ap.add_argument("--eval-every", type=int, default=100)
    ap.add_argument("--save-every", type=int, default=500)
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--min-lr", type=float, default=2e-6)
    ap.add_argument("--warmup", type=int, default=50)
    ap.add_argument("--lr-schedule", default="wsd", choices=["cosine", "constant", "wsd"])
    ap.add_argument("--wsd-decay-frac", type=float, default=0.2)
    ap.add_argument("--weight-decay", type=float, default=0.01)
    ap.add_argument("--grad-clip", type=float, default=1.0)
    ap.add_argument("--gate-acc", type=float, default=0.80)
    ap.add_argument("--seed", type=int, default=20261231)
    ap.add_argument("--amp", type=int, default=1)
    ap.add_argument("--skip-loss", type=float, default=0.0)
    ap.add_argument("--emit-npz-every", type=int, default=0)
    args = ap.parse_args(argv)

    if int(os.environ.get("WORLD_SIZE", "1")) <= 1:
        raise SystemExit("FSDP trainer requires torchrun with WORLD_SIZE>=2 (for 2B/3.5B multi-GPU)")
    dist.init_process_group(backend="nccl")
    rank = dist.get_rank(); world = dist.get_world_size()
    torch.cuda.set_device(rank)
    device = torch.device(f"cuda:{rank}")
    is_main = rank == 0
    random.seed(args.seed + rank); np.random.seed(args.seed + rank)
    torch.manual_seed(args.seed); torch.cuda.manual_seed_all(args.seed)
    rng = np.random.default_rng(args.seed + 7919 * rank)
    out_dir = Path(args.out_dir); out_dir.mkdir(parents=True, exist_ok=True)

    D = np.load(args.data, allow_pickle=False)
    ids = D["ids"].astype(np.int64); tg = D["tg"].astype(np.int64)
    lens = D["lens"].astype(np.int64); split = D["split"].astype(np.int64)
    train_idx = np.where(split == 0)[0]; val_idx = np.where(split == 1)[0]

    base_model = SpikingLM.from_npz(args.weights)
    cfg = dict(base_model.cfg)
    meta_steps = 0
    try:
        zm = np.load(args.weights, allow_pickle=False)
        if "__meta__" in zm.files:
            mm = json.loads(str(zm["__meta__"].item()))
            meta_steps = int(mm.get("steps", 0) or 0)
    except Exception:
        pass
    start_step = int(args.start_step) if int(args.start_step) >= 0 else meta_steps
    base_model = base_model.to(device)
    model = FSDP(base_model, sharding_strategy=ShardingStrategy.FULL_SHARD, device_id=rank,
                 sync_module_states=True, use_orig_params=True)
    n_params = int(sum(p.numel() for p in model.parameters()))
    teacher = None
    if args.teacher and args.kd_alpha > 0.0:
        teacher = ContinuousLM.from_npz(args.teacher).to(device).eval()
        for p in teacher.parameters():
            p.requires_grad_(False)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay, betas=(0.9, 0.95))
    scaler = torch.cuda.amp.GradScaler(enabled=bool(args.amp))
    steps_this_run = max(1, int(args.steps) - start_step)
    log_path = out_dir / "train_log.jsonl"
    progress = {"status": "running", "started": now(), "kind": "fsdp_full_shard",
                "params": n_params, "world_size": world, "start_step": start_step,
                "steps_total": int(args.steps), "fsdp": "FULL_SHARD", "gpu": torch.cuda.get_device_name(rank)}
    if is_main:
        write_json(out_dir / "progress.json", progress)

    def export_full(path: Path, extra: dict):
        cfg_wrap = FullStateDictConfig(offload_to_cpu=True, rank0_only=True)
        with FSDP.state_dict_type(model, StateDictType.FULL_STATE_DICT, cfg_wrap):
            sd = model.state_dict()
        if is_main:
            export_state_dict_to_npz(sd, cfg, path, extra_meta=extra)
            print(f"[{now()}] exported {path}", flush=True)

    running = []
    t0 = time.time()
    last_val = None
    for step in range(start_step + 1, args.steps + 1):
        rel = step - start_step - 1
        lr = lr_at(rel, steps_this_run, args.lr, args.min_lr, args.warmup, args.lr_schedule, args.wsd_decay_frac)
        for g in opt.param_groups:
            g["lr"] = lr
        idx = rng.choice(train_idx, size=args.batch, replace=False)
        x, y = make_batch(ids, tg, lens, idx, args.seq, rng, avoid_empty=True)
        x, y = x.to(device), y.to(device)
        opt.zero_grad(set_to_none=True)
        with torch.cuda.amp.autocast(enabled=bool(args.amp), dtype=torch.float16):
            logits = model(x)
            flat = logits.reshape(-1, logits.shape[-1]).float()
            tgf = y.reshape(-1); m = tgf != -100
            loss = F.cross_entropy(flat[m], tgf[m])
            if teacher is not None:
                with torch.no_grad(), torch.autocast(device_type="cuda", enabled=False):
                    tl = teacher(x).reshape(-1, logits.shape[-1]).float()[m]
                s = flat[m]
                kd = F.kl_div(F.log_softmax(s / args.kd_temp, dim=-1),
                              F.softmax(tl / args.kd_temp, dim=-1), reduction="batchmean") * (args.kd_temp ** 2)
                loss = loss + float(args.kd_alpha) * kd
        loss_v = float(loss.item())
        if (not math.isfinite(loss_v)) or (args.skip_loss > 0 and loss_v > args.skip_loss):
            opt.zero_grad(set_to_none=True); continue
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), args.grad_clip)
        scaler.step(opt); scaler.update()
        running.append(loss_v)
        if is_main and (step == start_step + 1 or step % max(1, args.log_every) == 0):
            el = time.time() - t0
            print(f"[{now()}] step {step}/{args.steps} loss={loss_v:.4f} lr={lr:.8f} elapsed={el:.1f}s", flush=True)
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"step": step, "loss": round(loss_v, 4), "lr": lr, "elapsed_s": round(el, 2)}) + "\n")
            progress.update(step=step, last_loss=round(loss_v, 4), lr=lr, elapsed_s=round(el, 2))
            write_json(out_dir / "progress.json", progress)
        do_eval = (step % max(1, args.eval_every) == 0) or (step == args.steps)
        if do_eval:
            val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
            last_val = val
            if is_main:
                print(f"[{now()}] EVAL step {step} val_loss={val['val_loss']:.4f} acc={val['val_token_acc']:.4f}", flush=True)
                progress["val"] = val
                write_json(out_dir / "progress.json", progress)
        if step % max(1, args.save_every) == 0 or step == args.steps:
            export_full(out_dir / "latest_lif_80m.npz", {
                "trained": True, "kind": "amika_spiking_transformer_scaled_fsdp", "steps": step,
                "val_loss": (last_val or {}).get("val_loss"), "val_token_acc": (last_val or {}).get("val_token_acc"),
                "world_size": world, "fsdp": "FULL_SHARD",
            })
    if last_val is None:
        last_val = evaluate(model, ids, tg, lens, val_idx, args.eval_seq, args.eval_batch, device, args.eval_batches)
    if is_main:
        gate_pass = bool(last_val.get("val_token_acc", 0.0) >= args.gate_acc and last_val.get("mean_firing_rate", 0.0) > 0.0)
        report = {"ok": True, "kind": "amika_spiking_transformer_scaled_fsdp_train",
                  "params": n_params, "world_size": world, "fsdp": "FULL_SHARD",
                  "val": last_val, "ema_val": None, "selected_final": "raw",
                  "gate_acc_threshold": float(args.gate_acc), "gate_pass": gate_pass,
                  "steps_total_target": int(args.steps), "start_step": int(start_step),
                  "elapsed_s": round(time.time() - t0, 2),
                  "honesty": "FSDP FULL_SHARD 多卡训练报告；未实际跑通前不得宣称该规模已完成。"}
        write_json(out_dir / "training_report.json", report)
        progress["status"] = "completed"; progress["gate_pass"] = gate_pass
        write_json(out_dir / "progress.json", progress)
    dist.barrier(); dist.destroy_process_group()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
