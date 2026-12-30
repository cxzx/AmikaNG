#!/usr/bin/env python3
"""T212 断点续训与显存峰值实测：两阶段可中断训练 + 不间断基准对照。

用法：
  python experiments/resume_memory_probe.py --workdir artifacts/t212 --interrupt-at 6 --steps 12
  python experiments/resume_memory_probe.py --workdir artifacts/t212 --resume --steps 12

输出：workdir/report.json（实测 loss、连续性误差、峰值显存与预算判定）。
CPU 环境无 CUDA 时如实记录 gpu_peak_mb=null、显存项 not_applicable，不伪造显存数字。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import torch
from torch import nn

CKPT_NAME = "ckpt.pt"


def build_model(seed: int = 2026) -> tuple[nn.Module, torch.Tensor, torch.Tensor]:
    torch.manual_seed(seed)
    model = nn.Sequential(nn.Linear(16, 32), nn.ReLU(), nn.Linear(32, 4))
    gen = torch.Generator().manual_seed(seed + 1)
    x = torch.randn(64, 16, generator=gen)
    y = torch.randn(64, 4, generator=gen)
    return model, x, y


def run_segment(model, x, y, start: int, end: int, opt, losses: list[float]) -> None:
    for _ in range(start, end):
        opt.zero_grad()
        loss = ((model(x) - y) ** 2).mean()
        loss.backward()
        opt.step()
        losses.append(round(float(loss.item()), 8))


def reference_losses(steps: int) -> list[float]:
    model, x, y = build_model()
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    losses: list[float] = []
    run_segment(model, x, y, 0, steps, opt, losses)
    return losses


def evaluate_budget(peak_mb: float | None, budget_mb: float) -> str:
    if peak_mb is None:
        return "not_applicable_no_cuda"
    return "pass" if peak_mb <= budget_mb else "fail"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", default="artifacts/t212_resume")
    ap.add_argument("--steps", type=int, default=12)
    ap.add_argument("--interrupt-at", type=int, default=6)
    ap.add_argument("--budget-mb", type=float, default=512.0)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    wd = Path(args.workdir)
    wd.mkdir(parents=True, exist_ok=True)
    ckpt_path = wd / CKPT_NAME
    device = "cuda" if torch.cuda.is_available() else "cpu"

    if not args.resume:
        model, x, y = build_model()
        model.to(device)
        opt = torch.optim.Adam(model.parameters(), lr=1e-3)
        losses: list[float] = []
        run_segment(model, x, y, 0, args.interrupt_at, opt, losses)
        torch.save({"model": model.state_dict(), "opt": opt.state_dict(),
                    "step": args.interrupt_at, "losses": losses}, ckpt_path)
        print(json.dumps({"phase": "interrupted", "step": args.interrupt_at,
                          "losses": losses, "ckpt": str(ckpt_path)}, ensure_ascii=False))
        return 0

    if not ckpt_path.exists():
        raise SystemExit(f"checkpoint not found: {ckpt_path}; run without --resume first")
    saved = torch.load(ckpt_path, map_location=device, weights_only=False)
    model, x, y = build_model()
    model.to(device)
    model.load_state_dict(saved["model"])
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    opt.load_state_dict(saved["opt"])
    losses = list(saved["losses"])
    start = int(saved["step"])

    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    t0 = time.perf_counter()
    run_segment(model, x, y, start, args.steps, opt, losses)
    elapsed = time.perf_counter() - t0
    peak_mb = (torch.cuda.max_memory_allocated() / (1024 ** 2)) if device == "cuda" else None

    ref = reference_losses(args.steps)
    tail = losses[start:]
    ref_tail = ref[start:]
    max_abs_diff = max((abs(a - b) for a, b in zip(tail, ref_tail)), default=0.0)
    continuous = max_abs_diff <= 1e-5
    budget_status = evaluate_budget(peak_mb, args.budget_mb)
    passed = continuous and budget_status in ("pass", "not_applicable_no_cuda")

    report = {
        "task": "T212",
        "measured_at_unix": round(time.time(), 3),
        "device": device,
        "steps": args.steps,
        "resumed_from_step": start,
        "losses": losses,
        "reference_losses": ref,
        "resume_max_abs_loss_diff": max_abs_diff,
        "loss_continuous": continuous,
        "gpu_peak_mb": peak_mb,
        "budget_mb": args.budget_mb,
        "budget_status": budget_status,
        "resume_segment_seconds": round(elapsed, 6),
        "passed": passed,
    }
    (wd / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
