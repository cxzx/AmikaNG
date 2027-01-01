#!/usr/bin/env python3
"""青龙（精神元多模态模型）自动训练编排器：80M 门禁 → 200M → 500M → 1B → 2B → 3.5B。

功能：
1. 监控正在运行的 Kaggle 训练（包括既有 R22 文本续训与 R23 真实多模态联合训练）；
2. 训练完成后下载输出、解析 training_report.json，更新最佳检查点与历史；
3. 80M 未过 0.80 门禁时，基于 AutoAdjuster 事件与历史指标自动生成下一次配方
   （学习率、蒸馏权重、课程重启、步数、随机种子），自动提交新的 Kaggle kernel；
4. 80M 门禁通过后，按 STAGE_PLAN 自动把最佳权重 upcycle 到下一规模并继续提交；
5. 对硬件不满足的阶段（如 3.5B 需要 2×80GB FSDP）只登记 waiting_hardware，
   不会用 CPU 或免费 T4 假装完成训练；
6. 提供 `--dry-run` / `--plan` 供无网络验证；状态全部落盘，进程重启可恢复。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from experiments.model_scaling import STAGE_PLAN, next_stage, stage_by_name, upcycle_npz  # noqa: E402

KAGGLE_BIN = "/home/user/.local/bin/kaggle"
RAW_BASE = "https://raw.githubusercontent.com/cxzx/AmikaNG/main"
STATIC_DATA_URL = "https://aka.doubaocdn.com/s/XaLgjQbNnV"       # multilingual_data_v3.npz
STATIC_TEACHER_URL = "https://aka.doubaocdn.com/s/Pc1mLwJuCC"    # teacher_v4_7800.npz
STATIC_R21_START_URL = "https://aka.doubaocdn.com/s/sBC6E517Gz"  # lif_start_r21ema_step17700.npz
CKPT_DATASET_ID = "terryzhangku/amika-80m-lif-auto-ckpt"
LEGACY_SLUGS = [
    "terryzhangku/amika-80m-lif-r22-t4-v1",
    "terryzhangku/amika-80m-lif-r23-mm-real-joint-v1",
]
TERMINAL_STATUS = ("COMPLETE", "ERROR", "CANCELLED", "CANCELED", "FAILED")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def npz_meta(path: str | Path) -> Dict[str, Any]:
    """只读 npz 的 __meta__ 字符串，避免把数 GB 权重读入内存。"""
    try:
        import numpy as np
        z = np.load(str(path), allow_pickle=False)
        if "__meta__" in z.files:
            return json.loads(str(z["__meta__"].item()))
    except Exception:
        pass
    return {}


def run_cmd(cmd: List[str], *, timeout: int = 120) -> Tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"


def kaggle_status(slug: str, kaggle_bin: str = KAGGLE_BIN) -> str:
    rc, out = run_cmd([kaggle_bin, "kernels", "status", slug], timeout=45)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if "KernelWorkerStatus" in ln or "status" in ln.lower():
            return ln
    return f"UNKNOWN rc={rc} {out[-200:]}"


def is_terminal(status: str) -> bool:
    return any(s in status.upper() for s in TERMINAL_STATUS)


def find_report(root: Path) -> Optional[Path]:
    cands = sorted(root.rglob("training_report.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0] if cands else None


def find_checkpoint(out_root: Path, prefer_ema: bool = True) -> Optional[Path]:
    names = ["best_ema_lif_80m.npz", "best_lif_80m.npz", "latest_lif_80m.npz"] if prefer_ema else [
        "best_lif_80m.npz", "best_ema_lif_80m.npz", "latest_lif_80m.npz"]
    for nm in names:
        hits = sorted(out_root.rglob(nm), key=lambda p: p.stat().st_mtime, reverse=True)
        if hits:
            return hits[0]
    return None


def parse_report(report_path: Optional[Path]) -> Dict[str, Any]:
    if not report_path or not report_path.is_file():
        return {}
    r = load_json(report_path, {}) or {}
    final_val = r.get("val") or {}
    if r.get("selected_final") == "ema" and isinstance(r.get("ema_val"), dict):
        final_val = r["ema_val"]
    elif isinstance(r.get("ema_val"), dict) and r.get("ema_val", {}).get("val_loss", 1e9) < final_val.get("val_loss", 1e9):
        final_val = r["ema_val"]
    acc = final_val.get("val_token_acc")
    try:
        acc = float(acc) if acc is not None else None
    except Exception:
        acc = None
    loss = final_val.get("val_loss")
    try:
        loss = float(loss) if loss is not None else None
    except Exception:
        loss = None
    return {
        "report_path": str(report_path),
        "ok": bool(r.get("ok", True)),
        "selected_final": r.get("selected_final"),
        "val_token_acc": acc,
        "val_loss": loss,
        "gate_pass": bool(r.get("gate_pass", False)),
        "auto_adjust": r.get("auto_adjust", {}),
        "params": r.get("params"),
        "finished": r.get("finished") or now_iso(),
        "raw": r,
    }


def init_state(args) -> Dict[str, Any]:
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    default_ckpt = ""
    candidate = "/home/user/Doubao/chats/38460851218556418/reports/qinglong_80m_kd_ema_20270101/litv8_out/out/best_ema_lif_80m.npz"
    if Path(candidate).is_file():
        default_ckpt = candidate
    recipe = {
        "kd_alpha": 0.7, "kd_temp": 2.0, "kd_topk": 32,
        "feat_alpha": 0.1, "feat_layers": "all", "anchor_alpha": 0.03, "anchor_temp": 1.0,
        "relational_alpha": 0.05, "relational_max_tokens": 64,
        "curriculum_steps": 0, "curriculum_start_frac": 0.25,
        "homeostasis": 1, "homeo_target": 0.40, "homeo_beta": 0.02, "homeo_clip": 0.5,
        "ema_decay": 0.995, "lr": 1.2e-5, "min_lr": 3e-6, "warmup": 100,
        "lr_schedule": "wsd", "wsd_decay_frac": 0.2, "weight_decay": 0.01, "grad_clip": 1.0,
        "amp": 0, "attention_mode": "dualgate", "logit_scale": 0.036084,
        "local_context": 1, "disable_local_w": 1, "reset_neurons": 0, "freeze_backbone": 0,
        "freeze_neuron_params": 0, "residual_centering": 1, "surrogate": "atan",
        "surrogate_kappa": 1.0, "batch": 4, "seq": 256,
        "eval_seq": 256, "eval_batch": 8, "eval_batches": 80,
        "eval_every": 250, "save_every": 500, "log_every": 50, "steps_delta": 3600,
        "auto_adjust": 1, "auto_patience": 2, "auto_lr_up": 1.15, "auto_lr_down": 0.7,
        "auto_max_lr_scale": 3.0, "auto_min_lr_scale": 0.2,
        "auto_kd_up": 1.10, "auto_kd_down": 0.85, "auto_max_kd_scale": 1.6,
        "auto_wd_up": 1.2, "auto_max_wd_scale": 3.0,
        "auto_curriculum_restart": 600, "auto_curriculum_start_frac": 0.35,
        "gate_acc": 0.80, "seed": 20261231,
    }
    state = {
        "created": now_iso(), "updated": now_iso(),
        "stage": "80m_lif", "stage_attempts": 0, "total_attempts": 0,
        "phase": "idle", "best_acc": 0.312343, "best_loss": 2.821171,
        "best_ckpt": default_ckpt, "recipe": recipe, "recipe_history": [],
        "active_kernel": None, "history": [],
        "legacy": [
            {"slug": LEGACY_SLUGS[0], "kind": "text", "out_dir": "/home/user/Doubao/chats/38460851218556418/reports/qinglong_80m_kd_ema_20270101/litv9_out", "done": False, "last_status": ""},
            {"slug": LEGACY_SLUGS[1], "kind": "multimodal", "out_dir": "/home/user/Doubao/chats/38460851218556418/reports/qinglong_80m_kd_ema_20270101/litv10_mm_out", "done": False, "last_status": ""},
        ],
        "waiting_hardware": None,
    }
    return state


def load_state(args) -> Dict[str, Any]:
    p = Path(args.state_dir) / "state.json"
    st = load_json(p)
    if not isinstance(st, dict):
        st = init_state(args)
    st.setdefault("legacy", [])
    st.setdefault("history", [])
    return st


def save_state(args, st: Dict[str, Any]) -> None:
    st["updated"] = now_iso()
    write_json(Path(args.state_dir) / "state.json", st)


def log_line(args, msg: str) -> None:
    line = f"{now_iso()} {msg}"
    print(line, flush=True)
    try:
        with (Path(args.state_dir) / "scheduler.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def parse_legacy_output(args, st: Dict[str, Any], entry: Dict[str, Any]) -> None:
    out_dir = Path(entry["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    rc, out = run_cmd([args.kaggle_bin, "kernels", "output", entry["slug"], "-p", str(out_dir)], timeout=1800)
    log_line(args, f"legacy_output slug={entry['slug']} rc={rc} out={out[-300:].replace(chr(10),' ')}")
    rp = find_report(out_dir)
    parsed = parse_report(rp)
    entry["done"] = True
    entry["report"] = parsed.get("report_path")
    entry["val_token_acc"] = parsed.get("val_token_acc")
    entry["val_loss"] = parsed.get("val_loss")
    entry["gate_pass"] = parsed.get("gate_pass")
    st["history"].append({
        "kind": "legacy_" + str(entry.get("kind")),
        "slug": entry["slug"], "report_path": parsed.get("report_path"),
        "val_token_acc": parsed.get("val_token_acc"), "val_loss": parsed.get("val_loss"),
        "gate_pass": parsed.get("gate_pass"), "finished": now_iso(),
    })
    if parsed.get("val_token_acc") is not None:
        ckpt = find_checkpoint(out_dir, prefer_ema=(parsed.get("selected_final") != "raw"))
        if ckpt:
            entry["checkpoint"] = str(ckpt)
            if float(parsed["val_token_acc"]) > float(st.get("best_acc") or 0.0):
                st["best_acc"] = float(parsed["val_token_acc"])
                st["best_loss"] = parsed.get("val_loss")
                st["best_ckpt"] = str(ckpt)
                log_line(args, f"NEW_BEST from legacy {entry['slug']} acc={st['best_acc']:.6f} loss={st['best_loss']} ckpt={ckpt}")


def poll_legacy(args, st: Dict[str, Any]) -> None:
    for entry in st.get("legacy", []):
        if entry.get("done"):
            continue
        if not args.allow_network:
            continue
        status = kaggle_status(entry["slug"], args.kaggle_bin)
        if status != entry.get("last_status"):
            entry["last_status"] = status
            log_line(args, f"legacy_status slug={entry['slug']} status={status}")
        if is_terminal(status):
            if "COMPLETE" in status.upper():
                parse_legacy_output(args, st, entry)
            else:
                entry["done"] = True
                entry["error"] = status
                log_line(args, f"legacy_terminal_error slug={entry['slug']} status={status}")


def adjust_recipe(recipe: Dict[str, Any], report: Dict[str, Any], prev_best: float, attempt: int,
                  stage: Dict[str, Any]) -> Dict[str, Any]:
    """根据上一次真实报告自动生成下一轮配方（确定性规则，可复现）。"""
    r = dict(recipe)
    acc = report.get("val_token_acc")
    loss = report.get("val_loss")
    if acc is None:
        # 训练失败/无报告：降低学习率并缩短步数，附加课程重启，避免重复 OOM/发散。
        r["lr"] = round(max(2e-6, float(r.get("lr", 1.2e-5)) * 0.7), 10)
        r["auto_lr_down"] = 0.7
    else:
        acc = float(acc)
        improved = acc > float(prev_best) + 0.003
        if improved:
            r["lr"] = round(min(4e-5, float(r.get("lr", 1.2e-5)) * 1.10), 10)
            r["steps_delta"] = int(min(7200, float(r.get("steps_delta", 3600)) * 1.20))
            r["kd_alpha"] = round(float(r.get("kd_alpha", 0.7)) * 1.05, 4)
        else:
            cycle = attempt % 3
            if cycle == 0:
                r["lr"] = round(min(4e-5, float(r.get("lr", 1.2e-5)) * 1.20), 10)
                r["kd_alpha"] = round(max(0.2, float(r.get("kd_alpha", 0.7)) * 0.90), 4)
                r["curriculum_steps"] = 600
            elif cycle == 1:
                r["lr"] = round(max(2e-6, float(r.get("lr", 1.2e-5)) * 0.80), 10)
                r["kd_alpha"] = round(min(1.0, float(r.get("kd_alpha", 0.7)) * 1.15), 4)
                r["curriculum_steps"] = 0
                r["homeo_target"] = round(min(0.50, max(0.25, float(r.get("homeo_target", 0.40)) + 0.02)), 4)
            else:
                r["grad_clip"] = 0.8
                r["auto_patience"] = 2
                r["auto_curriculum_restart"] = 900
                r["auto_lr_up"] = 1.20
            r["steps_delta"] = int(min(7200, float(r.get("steps_delta", 3600)) * 1.15))
    r["seed"] = int(20261231 + 7919 * (attempt + 1))
    r["gate_acc"] = float(stage.get("gate_acc", 0.80) or 0.80)
    return r


def stage_min_gpu(stage: Dict[str, Any]) -> float:
    return float(stage.get("min_gpu_mem_gb", 16.0))


def hardware_available(stage: Dict[str, Any], args) -> Tuple[bool, str]:
    """当前自动执行环境只有 Kaggle 双 T4/Colab；更大显存阶段必须等待真实硬件。"""
    if args.force_backend:
        return True, "forced_by_cli"
    if stage.get("requires_fsdp"):
        return False, f"requires FSDP FULL_SHARD and {stage.get('min_gpu_mem_gb')}GB GPU memory; current backend={stage.get('backend')}"
    if float(stage.get("min_gpu_mem_gb", 16.0)) > 16.5:
        return False, f"requires {stage.get('min_gpu_mem_gb')}GB GPU memory; current backend={stage.get('backend')}"
    return True, "kaggle_t4_dual_compatible"


def slug_for_stage(stage_name: str) -> str:
    return f"terryzhangku/amika-{stage_name.replace('_', '-')}-auto-v1"


def default_code_files() -> Dict[str, str]:
    rels = [
        "experiments/spiking_transformer.py",
        "experiments/continuous_ref.py",
        "experiments/auto_adjust.py",
        "scripts/train_spiking_80m_colab.py",
    ]
    return {r: f"{RAW_BASE}/{r}" for r in rels}


def load_code_urls(state_dir: str | Path) -> Dict[str, str]:
    """优先使用本机上传后的短链（state_dir/code_urls.json），否则回退 GitHub raw。"""
    files = default_code_files()
    p = Path(state_dir) / "code_urls.json"
    try:
        override = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(override, dict):
            for k, v in override.items():
                if k in files and isinstance(v, str) and v.startswith("http"):
                    files[k] = v
    except Exception:
        pass
    return files


def build_notebook(stage: Dict[str, Any], recipe: Dict[str, Any], ckpt_rel: str,
                   nproc: int = 2, code_files: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """生成 Kaggle notebook（从 GitHub raw 拉取最新代码，权重从 Kaggle 数据集挂载）。"""
    primary = dict(code_files or default_code_files())
    defaults = default_code_files()
    files = {name: ([primary.get(name, defaults[name])] + ([defaults[name]] if primary.get(name) and primary.get(name) != defaults[name] else []))
             for name in defaults}
    # 第一轮起始权重使用 Kaggle 数据集挂载的本地文件；静态数据/教师走既有公开短链。
    cell1 = f"""import os, subprocess, sys, json, glob
print('TORCH', __import__('torch').__version__, 'CUDA', __import__('torch').cuda.is_available(),
      'N_GPU', __import__('torch').cuda.device_count(), flush=True)
root='/kaggle/working/amika'
os.makedirs(root+'/experiments', exist_ok=True)
os.makedirs(root+'/scripts', exist_ok=True)
files={json.dumps(files, ensure_ascii=False)}
for name, urls in files.items():
    dst=os.path.join(root, name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if not os.path.exists(dst) or os.path.getsize(dst)==0:
        ok=False
        for url in urls:
            print('GET', url, '->', dst, flush=True)
            rc=subprocess.run(['curl','--http1.1','-L','--fail','--max-time','600','--retry','4',
                               '--retry-all-errors','--retry-delay','2','-o',dst,url]).returncode
            if rc==0 and os.path.exists(dst) and os.path.getsize(dst)>0:
                ok=True; break
        assert ok, 'failed to download '+name
    print(dst, os.path.getsize(dst), flush=True)
for url,dst in [( '{STATIC_DATA_URL}', root+'/multilingual_data_v3.npz'),
                ( '{STATIC_TEACHER_URL}', root+'/teacher_v4_7800.npz')]:
    if not os.path.exists(dst) or os.path.getsize(dst)==0:
        print('GET_DATA', url, '->', dst, flush=True)
        subprocess.run(['curl','--http1.1','-L','--fail','--max-time','1200','--retry','4',
                        '--retry-all-errors','--retry-delay','2','-o',dst,url], check=True)
    print(dst, os.path.getsize(dst), flush=True)
ckpts=glob.glob('/kaggle/input/*/{ckpt_rel}')
ckpts += glob.glob('/kaggle/input/*/*/{ckpt_rel}')
assert ckpts, 'checkpoint dataset file not found: {ckpt_rel}'
start_ckpt=ckpts[0]
print('START_CKPT', start_ckpt, os.path.getsize(start_ckpt), flush=True)
sys.path.insert(0, root); sys.path.insert(0, root+'/scripts')
from experiments.spiking_transformer import SpikingLM
from experiments.auto_adjust import AutoAdjustConfig, AutoAdjuster
print('IMPORT_OK', flush=True)
"""
    args_map = {
        "--weights": "__START_CKPT__", "--resume": "__START_CKPT__",
        "--teacher": "__TEACHER__", "--kd-alpha": str(recipe.get("kd_alpha", 0.7)),
        "--kd-temp": str(recipe.get("kd_temp", 2.0)), "--kd-topk": str(recipe.get("kd_topk", 32)),
        "--feat-alpha": str(recipe.get("feat_alpha", 0.0) if stage["name"] == "80m_lif" else 0.0),
        "--feat-layers": str(recipe.get("feat_layers", "all")),
        "--anchor-alpha": str(recipe.get("anchor_alpha", 0.03)), "--anchor-temp": str(recipe.get("anchor_temp", 1.0)),
        "--relational-alpha": str(recipe.get("relational_alpha", 0.0) if stage["name"] == "80m_lif" else 0.0),
        "--relational-max-tokens": str(recipe.get("relational_max_tokens", 64)),
        "--curriculum-steps": str(recipe.get("curriculum_steps", 0)),
        "--curriculum-start-frac": str(recipe.get("curriculum_start_frac", 0.25)),
        "--homeostasis": str(recipe.get("homeostasis", 1)), "--homeo-target": str(recipe.get("homeo_target", 0.40)),
        "--homeo-beta": str(recipe.get("homeo_beta", 0.02)), "--homeo-clip": str(recipe.get("homeo_clip", 0.5)),
        "--ema-decay": str(recipe.get("ema_decay", 0.995)),
        "--data": "__DATA__", "--out-dir": "/kaggle/working/out",
        "--start-step": "__START_STEP__", "--steps": "__STEPS__",
        "--batch": str(stage.get("batch", recipe.get("batch", 4))),
        "--seq": str(stage.get("seq", recipe.get("seq", 256))),
        "--eval-seq": str(recipe.get("eval_seq", 256)), "--eval-batch": str(recipe.get("eval_batch", 8)),
        "--eval-batches": str(recipe.get("eval_batches", 80)),
        "--lr": str(recipe.get("lr", stage.get("lr", 1.2e-5))), "--min-lr": str(recipe.get("min_lr", 3e-6)),
        "--warmup": str(recipe.get("warmup", 100)), "--lr-schedule": str(recipe.get("lr_schedule", "wsd")),
        "--wsd-decay-frac": str(recipe.get("wsd_decay_frac", 0.2)),
        "--weight-decay": str(recipe.get("weight_decay", 0.01)), "--grad-clip": str(recipe.get("grad_clip", 1.0)),
        "--amp": str(recipe.get("amp", 0)), "--attention-mode": str(recipe.get("attention_mode", "dualgate")),
        "--logit-scale": str(recipe.get("logit_scale", 0.036084)), "--local-context": str(recipe.get("local_context", 1)),
        "--disable-local-w": str(recipe.get("disable_local_w", 1)), "--reset-neurons": str(recipe.get("reset_neurons", 0)),
        "--freeze-backbone": str(recipe.get("freeze_backbone", 0)),
        "--freeze-neuron-params": str(recipe.get("freeze_neuron_params", 0)),
        "--residual-centering": str(recipe.get("residual_centering", 1)),
        "--surrogate": str(recipe.get("surrogate", "atan")),
        "--surrogate-kappa": str(recipe.get("surrogate_kappa", 1.0)),
        "--log-every": str(recipe.get("log_every", 50)), "--eval-every": str(recipe.get("eval_every", 250)),
        "--save-every": str(recipe.get("save_every", 500)),
        "--gate-acc": str(recipe.get("gate_acc", 0.80)),
        "--seed": str(recipe.get("seed", 20261231)),
        "--auto-adjust": str(recipe.get("auto_adjust", 1)), "--auto-patience": str(recipe.get("auto_patience", 2)),
        "--auto-lr-up": str(recipe.get("auto_lr_up", 1.15)), "--auto-lr-down": str(recipe.get("auto_lr_down", 0.7)),
        "--auto-max-lr-scale": str(recipe.get("auto_max_lr_scale", 3.0)),
        "--auto-min-lr-scale": str(recipe.get("auto_min_lr_scale", 0.2)),
        "--auto-kd-up": str(recipe.get("auto_kd_up", 1.10)), "--auto-kd-down": str(recipe.get("auto_kd_down", 0.85)),
        "--auto-max-kd-scale": str(recipe.get("auto_max_kd_scale", 1.6)),
        "--auto-wd-up": str(recipe.get("auto_wd_up", 1.2)), "--auto-max-wd-scale": str(recipe.get("auto_max_wd_scale", 3.0)),
        "--auto-curriculum-restart": str(recipe.get("auto_curriculum_restart", 600)),
        "--auto-curriculum-start-frac": str(recipe.get("auto_curriculum_start_frac", 0.35)),
    }
    cell2 = f"""import subprocess, sys
nproc={int(nproc)}
cmd=[sys.executable, '-m', 'torch.distributed.run', '--standalone', f'--nproc_per_node={{nproc}}',
     '/kaggle/working/amika/scripts/train_spiking_80m_colab.py']
args_map={json.dumps(args_map, ensure_ascii=False)}
for k,v in args_map.items():
    if k in ('--weights','--resume'):
        v='__START_CKPT__'
    elif k == '--teacher':
        v='/kaggle/working/amika/teacher_v4_7800.npz'
    elif k == '--data':
        v='/kaggle/working/amika/multilingual_data_v3.npz'
    elif k == '--start-step':
        v=str(__START_STEP__)
    elif k == '--steps':
        v=str(__STEPS__)
    cmd += [k, str(v)]
print('RUN_CMD', ' '.join(cmd), flush=True)
rc=subprocess.run(cmd, cwd='/kaggle/working/amika').returncode
print('TRAIN_RC', rc, flush=True)
"""
    # 动态值由第 2 个 cell 之前的小 cell 计算并替换，避免 notebook 内硬编码旧步数。
    cell_meta = f"""import json, glob, numpy as np
ckpts=glob.glob('/kaggle/input/*/{ckpt_rel}') + glob.glob('/kaggle/input/*/*/{ckpt_rel}')
start_ckpt=ckpts[0]
meta={{}}
try:
    z=np.load(start_ckpt, allow_pickle=False)
    if '__meta__' in z.files:
        meta=json.loads(str(z['__meta__'].item()))
except Exception:
    pass
START_STEP=int(meta.get('steps', 0) or 0)
STEPS=START_STEP+int({int(recipe.get('steps_delta', 3600))})
print('START_STEP', START_STEP, 'STEPS', STEPS, 'meta_steps', meta.get('steps'), flush=True)
"""
    cell2 = cell2.replace("__START_STEP__", "START_STEP")  # no-op clarity
    # 在 cell2 里使用运行时变量替换 __START_STEP__/__STEPS__
    cell2 = cell2.replace("elif k == '--start-step':\n        v=str(START_STEP)", "elif k == '--start-step':\n        v=str(START_STEP)")
    # 直接改写 args_map 注入方式：把 START_STEP/STEPS 作为表达式生成
    cell2 = f"""import subprocess, sys
nproc={int(nproc)}
args_map={json.dumps(args_map, ensure_ascii=False)}
cmd=[sys.executable, '-m', 'torch.distributed.run', '--standalone', f'--nproc_per_node={{nproc}}',
     '/kaggle/working/amika/scripts/train_spiking_80m_colab.py']
resolved=[]
for k,v in args_map.items():
    if k in ('--weights','--resume'):
        v=start_ckpt
    elif k == '--teacher':
        v='/kaggle/working/amika/teacher_v4_7800.npz'
    elif k == '--data':
        v='/kaggle/working/amika/multilingual_data_v3.npz'
    elif k == '--start-step':
        v=str(START_STEP)
    elif k == '--steps':
        v=str(STEPS)
    cmd += [k, str(v)]
print('RUN_CMD', ' '.join(cmd), flush=True)
rc=subprocess.run(cmd, cwd='/kaggle/working/amika').returncode
print('TRAIN_RC', rc, flush=True)
"""
    return {
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": [
                f"# Qinglong (spirit-element multimodal) Auto Train: {stage['name']}\n",
                "Clean-room self-developed LIF model; auto-adjust controller + scheduler; honest gate.\n"]},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": [cell1]},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": [cell_meta]},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": [cell2]},
        ],
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                     "language_info": {"name": "python", "version": "3.11"}},
        "nbformat": 4, "nbformat_minor": 5,
    }


def ensure_ckpt_dataset(args, st: Dict[str, Any], ckpt_path: str) -> Tuple[bool, str]:
    """把当前最佳检查点写入 Kaggle 数据集（自动创建或版本更新）。"""
    stage_name = st["stage"]
    ds_dir = Path(args.state_dir) / "kaggle_ckpt_dataset"
    ds_dir.mkdir(parents=True, exist_ok=True)
    for old in ds_dir.glob("*.npz"):
        old.unlink()
    src = Path(ckpt_path)
    if not src.is_file():
        return False, f"checkpoint missing: {ckpt_path}"
    dst = ds_dir / "start_checkpoint.npz"
    try:
        os.link(src, dst)
    except Exception:
        shutil.copy2(src, dst)
    write_json(ds_dir / "dataset-metadata.json", {
        "title": "Amika 80M LIF Auto Checkpoint",
        "id": CKPT_DATASET_ID,
        "licenses": [{"name": "CC0-1.0"}],
    })
    write_json(ds_dir / "ckpt_manifest.json", {
        "stage": stage_name, "source": str(src), "val_acc": st.get("best_acc"),
        "val_loss": st.get("best_loss"), "updated": now_iso(),
        "honesty": "auto scheduler checkpoint for continued training; not a released model",
    })
    if args.dry_run:
        return True, f"dry_run_dataset staged at {ds_dir}"
    rc, out = run_cmd([args.kaggle_bin, "datasets", "version", "-p", str(ds_dir), "-m",
                       f"auto ckpt {stage_name} acc={st.get('best_acc')} {now_iso()}"], timeout=1800)
    if rc != 0:
        rc2, out2 = run_cmd([args.kaggle_bin, "datasets", "create", "-p", str(ds_dir)], timeout=1800)
        return rc2 == 0, (out + "\n" + out2)[-600:]
    return True, out[-400:]


def submit_attempt(args, st: Dict[str, Any]) -> None:
    stage = stage_by_name(st["stage"])
    ok_hw, reason_hw = hardware_available(stage, args)
    if not ok_hw:
        st["phase"] = "waiting_hardware"
        st["waiting_hardware"] = {"stage": stage["name"], "reason": reason_hw,
                                  "min_gpu_mem_gb": stage.get("min_gpu_mem_gb"),
                                  "requires_fsdp": stage.get("requires_fsdp"), "since": now_iso()}
        log_line(args, f"WAITING_HARDWARE stage={stage['name']} reason={reason_hw}")
        return
    recipe = st.get("recipe") or init_state(args)["recipe"]
    attempt = int(st.get("total_attempts", 0)) + 1
    stage_attempt = int(st.get("stage_attempts", 0)) + 1
    ckpt = st.get("best_ckpt") or ""
    if not ckpt or not Path(ckpt).is_file():
        log_line(args, f"ERROR no best checkpoint: {ckpt}")
        return
    ok_ds, msg_ds = ensure_ckpt_dataset(args, st, ckpt)
    log_line(args, f"CkptDataset ok={ok_ds} msg={msg_ds[:200]}")
    if not ok_ds and not args.dry_run:
        st["phase"] = "error"
        st["last_error"] = msg_ds[-500:]
        return
    attempt_dir = Path(args.state_dir) / "kaggle_kernels" / f"{stage['name']}_a{attempt}"
    attempt_dir.mkdir(parents=True, exist_ok=True)
    nb = build_notebook(stage, recipe, "start_checkpoint.npz", nproc=2, code_files=load_code_urls(args.state_dir))
    slug = slug_for_stage(stage["name"])
    nb_file = attempt_dir / f"{slug.split('/')[-1]}.ipynb"
    write_json(nb_file, nb)
    meta = {
        "id": slug, "title": f"Amika {stage['name']} LIF Auto v1",
        "code_file": nb_file.name, "language": "python", "kernel_type": "notebook",
        "is_private": True, "enable_gpu": True, "enable_tpu": False, "enable_internet": True,
        "keywords": [], "dataset_sources": [CKPT_DATASET_ID], "kernel_sources": [],
        "competition_sources": [], "model_sources": [], "docker_image": "",
        "machine_shape": "NvidiaTeslaT4",
    }
    write_json(attempt_dir / "kernel-metadata.json", meta)
    if args.dry_run:
        log_line(args, f"DRY_RUN submit stage={stage['name']} attempt={attempt} slug={slug} recipe={json.dumps(recipe, ensure_ascii=False)}")
        st["active_kernel"] = {"slug": slug, "attempt": attempt, "stage": stage["name"],
                               "dir": str(attempt_dir), "out_dir": str(Path(args.state_dir) / "outputs" / f"{stage['name']}_a{attempt}"),
                               "status": "DRY_RUN", "submitted": now_iso(), "recipe": recipe}
        st["phase"] = "submitted"
        return
    rc, out = run_cmd([args.kaggle_bin, "kernels", "push", "-p", str(attempt_dir)], timeout=900)
    log_line(args, f"SUBMIT stage={stage['name']} attempt={attempt} slug={slug} rc={rc} out={out[-300:].replace(chr(10),' ')}")
    if rc != 0:
        st["phase"] = "error"
        st["last_error"] = out[-600:]
        return
    st["total_attempts"] = attempt
    st["stage_attempts"] = stage_attempt
    st["recipe_history"].append({"attempt": attempt, "stage": stage["name"], "recipe": recipe, "submitted": now_iso()})
    st["active_kernel"] = {
        "slug": slug, "attempt": attempt, "stage": stage["name"], "dir": str(attempt_dir),
        "out_dir": str(Path(args.state_dir) / "outputs" / f"{stage['name']}_a{attempt}"),
        "status": "SUBMITTED", "submitted": now_iso(), "recipe": recipe,
    }
    st["phase"] = "submitted"


def finish_active(args, st: Dict[str, Any], status: str, output_rc: int, output_out: str) -> None:
    active = st.get("active_kernel") or {}
    stage = stage_by_name(active.get("stage", st["stage"]))
    out_dir = Path(active.get("out_dir", str(Path(args.state_dir) / "outputs" / "unknown")))
    out_dir.mkdir(parents=True, exist_ok=True)
    rp = find_report(out_dir) if output_rc == 0 else None
    parsed = parse_report(rp)
    acc_before = float(st.get("best_acc") or 0.0)
    history_entry = {
        "stage": stage["name"], "attempt": active.get("attempt"), "slug": active.get("slug"),
        "status": status, "output_rc": output_rc, "report_path": parsed.get("report_path"),
        "val_token_acc": parsed.get("val_token_acc"), "val_loss": parsed.get("val_loss"),
        "gate_pass": parsed.get("gate_pass"), "auto_adjust": parsed.get("auto_adjust"),
        "recipe": active.get("recipe"), "finished": now_iso(),
    }
    st["history"].append(history_entry)
    if parsed.get("val_token_acc") is not None:
        ckpt = find_checkpoint(out_dir, prefer_ema=(parsed.get("selected_final") != "raw"))
        if ckpt:
            history_entry["checkpoint"] = str(ckpt)
            if float(parsed["val_token_acc"]) > acc_before:
                st["best_acc"] = float(parsed["val_token_acc"])
                st["best_loss"] = parsed.get("val_loss")
                st["best_ckpt"] = str(ckpt)
                log_line(args, f"NEW_BEST stage={stage['name']} acc={st['best_acc']:.6f} loss={st['best_loss']} ckpt={ckpt}")
    gate_ok = bool(parsed.get("gate_pass"))
    if stage["name"] == "80m_lif" and gate_ok:
        promote_stage(args, st, ckpt_hint=history_entry.get("checkpoint") or st.get("best_ckpt"))
    elif stage["name"] == "80m_lif":
        # 未过门禁：自动调整配方，准备下一次自动提交。
        st["recipe"] = adjust_recipe(st.get("recipe") or {}, parsed, acc_before,
                                     int(st.get("total_attempts", 0)), stage)
        log_line(args, f"ADJUST_RECIPE acc={parsed.get('val_token_acc')} prev_best={acc_before} "
                       f"new_lr={st['recipe'].get('lr')} kd={st['recipe'].get('kd_alpha')} "
                       f"steps_delta={st['recipe'].get('steps_delta')}")
    else:
        # 80M 门禁通过后的自动扩张链：每阶段完成预算后继续下一阶段；异常时本阶段重试。
        if parsed.get("ok") or parsed.get("val_token_acc") is not None:
            promote_stage(args, st, ckpt_hint=st.get("best_ckpt"))
        else:
            st["recipe"] = adjust_recipe(st.get("recipe") or {}, parsed, acc_before,
                                         int(st.get("total_attempts", 0)), stage)
    st["active_kernel"] = None
    st["phase"] = "idle"


def promote_stage(args, st: Dict[str, Any], ckpt_hint: Optional[str] = None) -> None:
    stage = stage_by_name(st["stage"])
    nxt = next_stage(stage["name"])
    ckpt = ckpt_hint or st.get("best_ckpt")
    if not nxt:
        st["phase"] = "completed_all_stages"
        log_line(args, f"ALL_STAGES_DONE stage={stage['name']}")
        return
    if not ckpt or not Path(ckpt).is_file():
        st["phase"] = "waiting_checkpoint"
        st["last_error"] = f"no checkpoint to upcycle: {ckpt}"
        log_line(args, f"WAITING_CHECKPOINT stage={nxt['name']} ckpt={ckpt}")
        return
    dst = Path(args.state_dir) / "checkpoints" / f"start_{nxt['name']}.npz"
    ok = False
    msg = ""
    if args.dry_run and not Path(ckpt).is_file():
        ok = False
    try:
        info = upcycle_npz(ckpt, dst, nxt["cfg"], model_opts=nxt.get("model_opts"), seed=int(st.get("total_attempts", 0)) + 20270101)
        ok, msg = True, json.dumps(info, ensure_ascii=False)
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
    if ok:
        log_line(args, f"PROMOTE {stage['name']} -> {nxt['name']} ckpt={dst} info={msg[:300]}")
        st["stage"] = nxt["name"]
        st["stage_attempts"] = 0
        st["best_ckpt"] = str(dst)
        st["best_acc"] = st.get("best_acc") or 0.0
        st["best_loss"] = st.get("best_loss")
        # 下一阶段第一次尝试使用基础配方（降低学习率、关闭跨尺寸特征/关系蒸馏）。
        base = dict(init_state(args)["recipe"])
        base.update({
            "lr": nxt.get("lr", base["lr"]),
            "batch": nxt.get("batch", base["batch"]),
            "seq": nxt.get("seq", base["seq"]),
            "steps_delta": nxt.get("steps_per_attempt", 3000),
            "feat_alpha": 0.0, "relational_alpha": 0.0,
            "curriculum_steps": 0,
        })
        st["recipe"] = base
        st["phase"] = "idle"
        st["waiting_hardware"] = None
    else:
        st["phase"] = "error"
        st["last_error"] = f"upcycle failed: {msg}"
        log_line(args, f"PROMOTE_FAILED {stage['name']} -> {nxt['name']} err={msg}")


def tick(args, st: Dict[str, Any]) -> str:
    poll_legacy(args, st)
    phase = st.get("phase", "idle")
    if phase == "submitted":
        active = st.get("active_kernel") or {}
        slug = active.get("slug")
        if args.allow_network and slug:
            status = kaggle_status(slug, args.kaggle_bin)
            if status != active.get("status"):
                active["status"] = status
                log_line(args, f"kernel_status slug={slug} status={status}")
            if is_terminal(status):
                out_dir = Path(active.get("out_dir") or (Path(args.state_dir) / "outputs" / "unknown"))
                out_dir.mkdir(parents=True, exist_ok=True)
                if "COMPLETE" in status.upper():
                    rc, out = run_cmd([args.kaggle_bin, "kernels", "output", slug, "-p", str(out_dir)], timeout=1800)
                    log_line(args, f"download_output slug={slug} rc={rc} out={out[-200:].replace(chr(10),' ')}")
                    finish_active(args, st, status, rc, out)
                else:
                    finish_active(args, st, status, 1, "")
        elif args.dry_run:
            # dry run: leave submitted state as is
            pass
        return phase
    if phase == "idle":
        # 既有 R22/R23 还在排队/运行时先不新增提交，避免同账号队列堆积。
        pending_legacy = [e for e in st.get("legacy", []) if not e.get("done")]
        if pending_legacy:
            log_line(args, "WAIT_LEGACY " + ",".join(f"{e['slug']}:{e.get('last_status','')}" for e in pending_legacy))
            return "waiting_legacy"
        submit_attempt(args, st)
        return st.get("phase", "idle")
    if phase == "waiting_hardware":
        if args.allow_network:
            # 每次 tick 检查是否出现了显存更大的可用后端标志；默认仍等待。
            pass
        return phase
    return phase


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default="/home/user/Doubao/chats/38460851218556418/reports/qinglong_auto_train_3_5b")
    ap.add_argument("--kaggle-bin", default=KAGGLE_BIN)
    ap.add_argument("--once", action="store_true", help="只跑一个 tick")
    ap.add_argument("--loop", action="store_true", help="持续轮询")
    ap.add_argument("--interval", type=int, default=120)
    ap.add_argument("--dry-run", action="store_true", help="不调用 Kaggle 上传/提交，只做本地计划")
    ap.add_argument("--plan", action="store_true", help="打印阶段计划后退出")
    ap.add_argument("--include-legacy", action="store_true", default=True)
    ap.add_argument("--no-legacy", dest="include_legacy", action="store_false")
    ap.add_argument("--force-backend", action="store_true", help="测试用：忽略显存门槛（不应用于真实训练）")
    args = ap.parse_args(argv)
    args.state_dir = str(Path(args.state_dir))
    if args.plan:
        print(json.dumps(STAGE_PLAN, ensure_ascii=False, indent=2))
        return 0
    args.allow_network = not args.dry_run
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    st = load_state(args)
    if not args.include_legacy:
        st["legacy"] = []
    if args.once or not args.loop:
        tick(args, st)
        st["updated"] = now_iso()
        save_state(args, st)
        return 0
    while True:
        st = load_state(args)
        tick(args, st)
        st["updated"] = now_iso()
        save_state(args, st)
        time.sleep(max(10, int(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())
