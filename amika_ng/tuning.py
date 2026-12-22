"""安装 / 首次运行时自动检测电脑配置并调优（自研，仅标准库 + 本项目硬件探测）。

安装程序在释放程序文件后会调用 `python -m amika_ng tune`（也随 setup 在新建配置时自动执行）：
  * 检测 CPU 线程数、内存、独显 / 集显（厂商与显存）、NPU；
  * 按配置给出最优参数：上下文长度 n_ctx、线程数、批大小 n_batch、KV Cache 精度、ASR 线程数、
    Windows ML 执行设备偏好、显存预留；
  * 结合内置模型目录给出与本机配置匹配的推荐模型档位（catalog.recommend_model）；
  * 把调优结果写入 config.json（保留用户其它设置），并把硬件画像与调优理由存入 config["tuning"] 便于查看。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Optional

from .hardware import HardwareProfile, detect_hardware


def _gpu_row(g) -> dict:
    return {"name": getattr(g, "name", ""), "kind": getattr(g, "kind", ""),
            "vendor": getattr(g, "vendor", ""),
            "vram_mb": float(getattr(g, "vram_total_mb", 0) or 0),
            "vram_free_mb": float(getattr(g, "vram_free_mb", 0) or 0)}


def hardware_summary(hw: HardwareProfile) -> dict:
    gpus = list(hw.gpus or [])
    discrete = [g for g in gpus if str(getattr(g, "kind", "")) == "discrete"]
    best = max(discrete, key=lambda g: float(getattr(g, "vram_total_mb", 0) or 0)) if discrete else None
    npus = [getattr(n, "name", str(n)) for n in (getattr(hw, "npus", None) or [])]
    return {
        "cpu_threads": int(hw.cpu_threads or 0),
        "ram_gb": round(float(hw.ram_total_mb or 0) / 1024, 1),
        "gpus": [_gpu_row(g) for g in gpus],
        "best_gpu": _gpu_row(best) if best is not None else None,
        "has_discrete_gpu": best is not None,
        "has_integrated_gpu": any(str(getattr(g, "kind", "")) == "integrated" for g in gpus),
        "npu": bool(npus),
        "npus": npus,
    }


def compute_tuning(hw: Optional[HardwareProfile] = None,
                   available_models: Optional[list[str]] = None) -> dict:
    """根据硬件画像计算推荐设置（不读写文件）。"""
    hw = hw or detect_hardware()
    summary = hardware_summary(hw)
    threads = max(1, int(hw.cpu_threads or 4))
    ram_gb = float(hw.ram_total_mb or 0) / 1024
    best = summary["best_gpu"]
    vram_gb = (float(best["vram_mb"]) / 1024) if best else 0.0
    gpu_label = (f"{best['name']}（{vram_gb:.1f} GB 显存）" if best else "无独显（纯 CPU）")

    reasons: list[str] = []
    # 线程：给界面 / 字幕 / 系统留出余量；同传 ASR 与 LLM 并行时各用一半
    llm_threads = max(2, threads - 2) if threads >= 4 else max(1, threads)
    asr_threads = max(2, threads // 2)
    # 上下文长度与批大小按显存/内存分档
    if best is not None and vram_gb >= 12:
        n_ctx, n_batch, kv = 16384, 1024, "f16"
        reasons.append("独显显存 ≥ 12GB：上下文放宽到 16384，批大小 1024，充分发挥大显存")
    elif best is not None and vram_gb >= 6:
        n_ctx, n_batch, kv = 8192, 512, "f16"
        reasons.append("独显显存 6~12GB：上下文 8192，速度与显存占用均衡")
    elif best is not None:
        n_ctx, n_batch, kv = 4096, 512, "f16"
        reasons.append(f"独显显存 {vram_gb:.1f}GB：上下文 4096，GPU 层数由原生引擎按安全上限自动限制，避免显存不足 / device lost")
    else:
        n_ctx = 4096 if ram_gb >= 16 else 2048
        n_batch = 512
        kv = "f16"
        reasons.append("未检测到独显：纯 CPU 推理，上下文按内存大小设为 " + str(n_ctx))

    settings = {
        "local.n_ctx": int(n_ctx),
        "local.n_threads": int(llm_threads),
        "local.n_batch": int(n_batch),
        "local.kv_cache_type": kv,
        "local.vram_reserve_mb": 800 if (best is not None and vram_gb <= 4) else 600,
        "interpret.asr.threads": int(asr_threads),
        "interpret.vad.engine": "auto",
        "ui.winml_provider": "auto",
    }
    reasons.append(f"CPU {threads} 线程 / 内存 {ram_gb:.1f} GB：推理线程 {llm_threads}，语音识别线程 {asr_threads}（留余量给界面与系统）")
    reasons.append(f"显卡：{gpu_label}" + ("；集显保留给视觉 / 桌面" if summary["has_integrated_gpu"] and best else ""))
    if summary["npu"]:
        reasons.append("检测到 NPU：Windows ML 执行设备设为 auto（优先 NPU → DirectML GPU → CPU）")
    else:
        reasons.append("未检测到 NPU：Windows ML 自动选择 DirectML GPU 或 CPU")

    rec = None
    try:
        from .catalog import recommend_model
        r = recommend_model(hw)
        rec = {"id": r["model"]["id"], "name": r["model"]["name"], "size_gb": r["model"]["size_gb"],
               "reason": r.get("reason", "")}
    except Exception:
        rec = None
    return {"hardware": summary, "settings": settings, "reasons": reasons,
            "recommended_model": rec, "available_models": list(available_models or [])}


def _set_path(raw: dict, dotted: str, value) -> None:
    parts = dotted.split(".")
    cur = raw
    for key in parts[:-1]:
        if not isinstance(cur.get(key), dict):
            cur[key] = {}
        cur = cur[key]
    cur[parts[-1]] = value


def apply_tuning(root: str | os.PathLike | None = None, hw: Optional[HardwareProfile] = None,
                 *, dry_run: bool = False, log: Optional[Callable[[str], None]] = None) -> dict:
    """检测硬件并把调优设置写入 <root>/config.json；返回报告（含 applied 与 config_path）。"""
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    cfg_path = root / "config.json"
    example = root / "config.example.json"
    if not cfg_path.is_file() and example.is_file() and not dry_run:
        cfg_path.write_text(example.read_text(encoding="utf-8-sig"), encoding="utf-8")
    raw: dict = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception as exc:
            if log:
                log(f"  [警告] 读取 config.json 失败（将按默认重建调优字段）：{exc}")
            raw = {}
    available = []
    models_dir = root / str((raw.get("local") or {}).get("model_dir") or "models")
    if models_dir.is_dir():
        available = sorted(p.name for p in models_dir.glob("*.gguf"))
    report = compute_tuning(hw, available)
    changes: dict = {}
    for dotted, value in report["settings"].items():
        old = _get_path(raw, dotted)
        _set_path(raw, dotted, value)
        if old != value:
            changes[dotted] = {"from": old, "to": value}
    # 若尚未选定模型且已有模型文件：保留用户选择；没有模型时仅记录推荐档位
    if not raw.get("local"):
        raw["local"] = {}
    rec = report.get("recommended_model")
    if rec and not report.get("available_models") \
            and not str(raw["local"].get("model_id") or "").strip() \
            and not str(raw["local"].get("active_model") or "").strip():
        raw["local"]["model_id"] = rec["id"]
    raw["tuning"] = {
        "auto": True,
        "hardware": report["hardware"],
        "settings": report["settings"],
        "reasons": report["reasons"],
        "recommended_model": rec,
        "changes": changes,
    }
    report["changes"] = changes
    report["config_path"] = str(cfg_path)
    report["applied"] = False
    if not dry_run:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg_path.with_name(cfg_path.name + ".tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, cfg_path)
        report["applied"] = True
    if log:
        log(format_tuning_text(report))
    return report


def _get_path(raw: dict, dotted: str):
    cur = raw
    for key in dotted.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def format_tuning_text(report: dict) -> str:
    hw = report.get("hardware") or {}
    lines = ["【电脑配置自动检测】"]
    lines.append(f"  CPU: {hw.get('cpu_threads', 0)} 线程 | 内存: {hw.get('ram_gb', 0)} GB")
    gpus = hw.get("gpus") or []
    if gpus:
        for g in gpus:
            vram = f"{float(g.get('vram_mb') or 0) / 1024:.1f} GB" if float(g.get("vram_mb") or 0) > 0 else "显存未知"
            kind = {"discrete": "独显", "integrated": "集显"}.get(str(g.get("kind")), "显卡")
            lines.append(f"  显卡: [{kind}] {g.get('name')}（{vram}）")
    else:
        lines.append("  显卡: 未检测到")
    lines.append(f"  NPU: {'有' if hw.get('npu') else '未检测到'}")
    lines.append("【自动调优】")
    s = report.get("settings") or {}
    for k, v in s.items():
        lines.append(f"  {k} = {v}")
    for r in report.get("reasons") or []:
        lines.append(f"  · {r}")
    rec = report.get("recommended_model")
    if rec:
        lines.append(f"【推荐本地模型】{rec.get('name')}（{rec.get('size_gb')} GB）— {rec.get('reason')}")
    if report.get("applied"):
        lines.append(f"已写入配置: {report.get('config_path')}")
    return "\n".join(lines)