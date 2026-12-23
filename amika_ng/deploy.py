"""Amika 自研超模部署引擎（amika-deploy/v1）。

定位：把"模型权重 + 运行时 + 硬件画像 + 服务入口"收敛为一份可校验、可迁移、
可自愈的部署清单，提供与主流本地模型运行器同级的部署体验，但完全使用 Amika
自研实现（纯标准库，零强制依赖）。

设计思想来源（clean-room，仅借鉴公开 README/文档的部署概念，不复制任何第三方源码）：
- Ollama：模型清单 + 本机守护进程 + OpenAI 兼容端点（/v1/chat/completions）；
- llama.cpp：单二进制托管推理服务、显式端口/上下文/加速参数；
- vLLM：部署前检查与 OpenAI 兼容服务抽象；
- Jan：桌面应用内置模型管理器 + 本地 API 服务开关；
- Open WebUI：容器/数据卷持久化 + 离线优先环境变量。
详见 docs/cleanroom_deployment_learning_2026.md。

清单 schema（amika-deploy/v1）::

    {
      "schema": "amika-deploy/v1",
      "name": "amika-super",
      "version": "0.41.15",
      "engine": "selfmodel",
      "model": {"name": "model.npz", "format": "npz", "bytes": ..., "sha256": "..."},
      "files": [{"name": "...", "bytes": ..., "sha256": "..."}],
      "hardware": {"min_ram_mb": 256, "recommended_ram_mb": 1024, "min_disk_mb": 128, "min_vram_mb": 0},
      "service": {"host": "127.0.0.1", "port": 5800, "api": ["openai"], "health": "/v1/models"},
      "meta": {"arch": "selflm", "quant": "int8"}
    }
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

SCHEMA = "amika-deploy/v1"
ENGINE = "selfmodel"
DEFAULT_NAME = "amika-super"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5800
DEPLOYMENT_FILE = "deployment.json"
COMPOSE_FILE = "docker-compose.yml"
LAUNCHERS = ("amika-serve.cmd", "amika-serve.sh", "amika-ng.service")
MODEL_SUFFIXES = (".npz", ".npy", ".safetensors", ".gguf", ".bin", ".pt", ".json", ".txt", ".model", ".vocab")

# 自研档位表：与 amika_ng.supermode 的 lite/nano/micro/standard/pro/ultra 同轴，
# 这里只描述"部署所需资源门槛"，避免循环导入。
TIERS: dict[str, dict[str, Any]] = {
    "lite": {"min_ram_mb": 128, "min_disk_mb": 64, "context": 512,
             "label": "极简（Lite 内核）", "desc": "纯标准库内核，无 GPU 也能跑"},
    "nano": {"min_ram_mb": 256, "min_disk_mb": 96, "context": 768,
             "label": "轻量", "desc": "小内存设备 / 老旧笔记本"},
    "micro": {"min_ram_mb": 512, "min_disk_mb": 128, "context": 1024,
              "label": "微型", "desc": "普通办公本，CPU 实时推理"},
    "standard": {"min_ram_mb": 1024, "min_disk_mb": 256, "context": 1536,
                 "label": "标准", "desc": "主流 8GB+ 内存设备，自动选择 CPU/CUDA"},
    "pro": {"min_ram_mb": 2048, "min_disk_mb": 512, "context": 2048,
            "label": "专业", "desc": "独立显卡 / 大内存工作站"},
    "ultra": {"min_ram_mb": 4096, "min_disk_mb": 1024, "context": 3072,
              "label": "旗舰", "desc": "高配工作站与服务器节点"},
}
TIER_ORDER = ("lite", "nano", "micro", "standard", "pro", "ultra")


def _pkg_version() -> str:
    try:
        from . import __version__  # type: ignore
        return str(__version__)
    except Exception:
        return "0.0.0"


def _norm_rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.name


def sha256_file(path: str | os.PathLike[str], chunk_size: int = 1 << 20) -> str:
    """流式计算文件 SHA-256（不把大模型读进内存）。"""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk_size)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def file_record(path: str | os.PathLike[str], name: Optional[str] = None) -> dict[str, Any]:
    p = Path(path)
    return {"name": name or p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)}


def build_manifest(
    model_dir: str | os.PathLike[str],
    *,
    name: str = DEFAULT_NAME,
    version: Optional[str] = None,
    arch: Optional[str] = None,
    quant: Optional[str] = None,
    min_ram_mb: int = 256,
    recommended_ram_mb: int = 1024,
    min_disk_mb: int = 128,
    min_vram_mb: int = 0,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    description: str = "",
    created_at: Optional[str] = None,
) -> dict[str, Any]:
    """扫描模型目录生成 amika-deploy/v1 部署清单。"""
    root = Path(model_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"模型目录不存在: {root}")
    files: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = _norm_rel(path, root)
        if rel.startswith(".") or rel.split("/")[0] in {"__pycache__", ".git"}:
            continue
        if path.name in {DEPLOYMENT_FILE, COMPOSE_FILE, *LAUNCHERS}:
            continue
        if path.suffix.lower() not in MODEL_SUFFIXES:
            continue
        if path.stat().st_size <= 0:
            continue
        files.append(file_record(path, rel))
    if not files:
        raise ValueError(f"模型目录中没有可部署文件（期望后缀 {', '.join(MODEL_SUFFIXES)}）: {root}")
    preferred = [f for f in files if f["name"].endswith((".npz", ".safetensors", ".gguf"))]
    primary = preferred[0] if preferred else files[0]
    primary_fmt = Path(primary["name"]).suffix.lstrip(".").lower() or "bin"
    meta: dict[str, Any] = {"arch": arch or "selflm"}
    if quant:
        meta["quant"] = quant
    tok = next((f["name"] for f in files if Path(f["name"]).name == "tokenizer.json"), None)
    if tok:
        meta["tokenizer"] = tok
    total_bytes = sum(f["bytes"] for f in files)
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "name": name,
        "version": version or _pkg_version(),
        "engine": ENGINE,
        "description": description or "Amika 自研超模（NumPy Transformer）部署清单",
        "model": {"name": primary["name"], "format": primary_fmt,
                  "bytes": primary["bytes"], "sha256": primary["sha256"]},
        "files": files,
        "total_bytes": total_bytes,
        "hardware": {
            "min_ram_mb": int(min_ram_mb),
            "recommended_ram_mb": int(recommended_ram_mb),
            "min_disk_mb": int(max(min_disk_mb, total_bytes // (1024 * 1024) + 32)),
            "min_vram_mb": int(min_vram_mb),
        },
        "service": {
            "host": host, "port": int(port), "api": ["openai"],
            "health": "/v1/models", "chat": "/v1/chat/completions",
        },
        "meta": meta,
        "created_at": created_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    manifest["digest"] = manifest_digest(manifest)
    return manifest


def manifest_digest(manifest: dict[str, Any]) -> str:
    """对清单核心字段做规范化 JSON 摘要，用作部署指纹。"""
    core = {k: manifest.get(k) for k in ("schema", "name", "version", "engine", "model", "files", "hardware", "service", "meta")}
    blob = json.dumps(core, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def validate_manifest(doc: Any, base_dir: Optional[str | os.PathLike[str]] = None) -> list[str]:
    """校验清单结构；给出 base_dir 时额外核对文件存在/大小/SHA-256。"""
    errs: list[str] = []
    if not isinstance(doc, dict):
        return ["清单必须是 JSON 对象"]
    if doc.get("schema") != SCHEMA:
        errs.append(f"schema 应为 {SCHEMA}，实际 {doc.get('schema')!r}")
    for key in ("name", "version", "engine", "model", "files", "hardware", "service"):
        if key not in doc:
            errs.append(f"缺少字段: {key}")
    model = doc.get("model") if isinstance(doc.get("model"), dict) else {}
    if not model.get("name") or not model.get("sha256"):
        errs.append("model 需要 name 与 sha256")
    files = doc.get("files")
    if not isinstance(files, list) or not files:
        errs.append("files 必须是非空数组")
        files = []
    names = set()
    for idx, ent in enumerate(files):
        if not isinstance(ent, dict) or not ent.get("name") or not ent.get("sha256"):
            errs.append(f"files[{idx}] 缺少 name/sha256")
            continue
        if ent["name"] in names:
            errs.append(f"files 存在重复条目: {ent['name']}")
        names.add(ent["name"])
    if model.get("name") and files and model["name"] not in names:
        errs.append(f"主模型 {model['name']} 未出现在 files 列表中")
    for key in ("min_ram_mb", "min_disk_mb"):
        if key in (doc.get("hardware") or {}) and not isinstance(doc["hardware"][key], (int, float)):
            errs.append(f"hardware.{key} 必须是数字")
    if "digest" in doc and doc.get("digest") != manifest_digest(doc):
        errs.append("digest 与清单内容不一致（清单被改动或摘要算法不匹配）")
    if base_dir is not None:
        root = Path(base_dir).expanduser().resolve()
        for ent in files:
            p = root / ent["name"]
            if not p.is_file():
                errs.append(f"缺少模型文件: {ent['name']}")
                continue
            if ent.get("bytes") is not None and p.stat().st_size != int(ent["bytes"]):
                errs.append(f"文件大小不符: {ent['name']}（期望 {ent['bytes']}，实际 {p.stat().st_size}）")
            elif sha256_file(p) != ent["sha256"]:
                errs.append(f"文件 SHA-256 不符: {ent['name']}")
    return errs


def _ram_bytes() -> tuple[int, int]:
    """返回 (total, available) 字节；纯标准库，跨平台。"""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullTotalPhys), int(st.ullAvailPhys)
        except Exception:
            pass
    if sys.platform.startswith("linux"):
        try:
            vals: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                key, _, rest = line.partition(":")
                bits = rest.split()
                if bits:
                    vals[key.strip()] = int(bits[0]) * 1024
            total = vals.get("MemTotal", 0)
            avail = vals.get("MemAvailable", vals.get("MemFree", 0))
            if total:
                return total, avail
        except Exception:
            pass
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")  # type: ignore[attr-defined]
        return int(total), int(total * 3 // 5)
    except Exception:
        return 0, 0


def _probe_gpu() -> Optional[dict[str, Any]]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode != 0 or not out.stdout.strip():
            return None
        first = out.stdout.strip().splitlines()[0]
        name, _, mem = first.partition(",")
        return {"name": name.strip(), "vram_mb": int(float(mem.strip() or 0))}
    except Exception:
        return None


def probe_host(target_dir: Optional[str | os.PathLike[str]] = None) -> dict[str, Any]:
    """探测本机硬件画像（CPU/RAM/磁盘/GPU/Python/平台）。"""
    total_b, avail_b = _ram_bytes()
    try:
        target = Path(target_dir).expanduser().resolve() if target_dir else Path.home()
        while not target.exists() and target.parent != target:
            target = target.parent
        du = shutil.disk_usage(target)
        disk_total, disk_free = du.total, du.free
    except Exception:
        disk_total = disk_free = 0
    gpu = _probe_gpu()
    return {
        "platform": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "cpu_count": os.cpu_count() or 1,
        "ram_total_mb": int(total_b // (1024 * 1024)),
        "ram_avail_mb": int(avail_b // (1024 * 1024)),
        "disk_total_mb": int(disk_total // (1024 * 1024)),
        "disk_free_mb": int(disk_free // (1024 * 1024)),
        "gpu": gpu,
        "device": "cuda" if gpu and gpu.get("vram_mb", 0) >= 512 else "cpu",
        "numpy_available": importlib.util.find_spec("numpy") is not None,
    }


def choose_tier(host: dict[str, Any], manifest: Optional[dict[str, Any]] = None) -> str:
    """按硬件资源自动挑选可承载的最高档位（只看资源门槛，不猜性能）。"""
    ram = int(host.get("ram_total_mb") or 0)
    disk = int(host.get("disk_free_mb") or 0)
    req_ram = int(((manifest or {}).get("hardware") or {}).get("min_ram_mb") or 0)
    picked = "lite"
    for t in TIER_ORDER:
        spec = TIERS[t]
        if spec["min_ram_mb"] <= max(ram * 0.7, 128) and spec["min_disk_mb"] <= max(disk, 64):
            if spec["min_ram_mb"] >= req_ram or t == "lite":
                picked = t
    return picked


def plan_deployment(
    manifest: dict[str, Any],
    *,
    host: Optional[dict[str, Any]] = None,
    tier: str = "auto",
    host_addr: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    out_dir: str | os.PathLike[str] = ".amika-deploy",
    model_dir: Optional[str | os.PathLike[str]] = None,
    config_path: Optional[str | os.PathLike[str]] = None,
) -> dict[str, Any]:
    """生成部署计划：档位、设备、资源预算、检查项、启动命令与 OpenAI 端点。"""
    host_info = host or probe_host(out_dir)
    t = tier if tier in TIERS else choose_tier(host_info, manifest)
    spec = TIERS[t]
    hw = manifest.get("hardware") or {}
    need_ram = max(int(hw.get("min_ram_mb") or 0), spec["min_ram_mb"])
    need_disk = max(int(hw.get("min_disk_mb") or 0), spec["min_disk_mb"])
    total_mb = int(manifest.get("total_bytes") or 0) // (1024 * 1024)
    need_disk = max(need_disk, total_mb + 32)
    gpu = host_info.get("gpu")
    want_vram = int(hw.get("min_vram_mb") or 0)
    if gpu and int(gpu.get("vram_mb") or 0) >= max(want_vram, 512):
        device, device_reason = "cuda", f"检测到 NVIDIA GPU: {gpu.get('name')} ({gpu.get('vram_mb')} MB)"
    else:
        device, device_reason = "cpu", "未检测到满足条件的 CUDA GPU，使用 CPU/NumPy 路径"
    checks = [
        {"id": "python", "ok": sys.version_info >= (3, 9),
         "detail": f"Python {platform.python_version()}（要求 >= 3.9）"},
        {"id": "ram", "ok": host_info.get("ram_total_mb", 0) >= need_ram,
         "detail": f"内存 {host_info.get('ram_total_mb', 0)} MB / 需 {need_ram} MB"},
        {"id": "disk", "ok": host_info.get("disk_free_mb", 0) >= need_disk,
         "detail": f"磁盘可用 {host_info.get('disk_free_mb', 0)} MB / 需 {need_disk} MB"},
    ]
    warnings: list[str] = []
    if not host_info.get("numpy_available"):
        warnings.append("未检测到 NumPy：自研主核推理将退化到纯 Python Lite 路径")
    if total_mb and host_info.get("ram_avail_mb", 0) < need_ram:
        warnings.append("当前可用内存低于需求，建议关闭其他程序或降低档位")
    py = host_info.get("python_executable") or sys.executable
    serve_cmd = [py, "-m", "amika_ng", "serve", "--host", str(host_addr), "--port", str(int(port))]
    if config_path:
        serve_cmd += ["--config", str(config_path)]
    env = {
        "AMIKA_DEPLOY_SCHEMA": SCHEMA,
        "AMIKA_DEPLOY_TIER": t,
        "AMIKA_DEPLOY_DEVICE": device,
        "AMIKA_DEPLOY_CONTEXT": str(spec["context"]),
        "AMIKA_DEPLOY_OUT": str(Path(out_dir).expanduser()),
    }
    return {
        "schema": "amika-deploy-plan/v1",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "name": manifest.get("name") or DEFAULT_NAME,
        "version": manifest.get("version") or _pkg_version(),
        "tier": t,
        "tier_label": spec["label"],
        "tier_desc": spec["desc"],
        "device": device,
        "device_reason": device_reason,
        "context": spec["context"],
        "tier_available": [x for x in TIER_ORDER if TIERS[x]["min_ram_mb"] <= max(int(host_info.get("ram_total_mb") or 0), 128)],
        "hardware_need": {"ram_mb": need_ram, "disk_mb": need_disk, "vram_mb": want_vram},
        "host": host_info,
        "model_dir": str(Path(model_dir).expanduser().resolve()) if model_dir else None,
        "out_dir": str(Path(out_dir).expanduser().resolve()),
        "manifest_digest": manifest.get("digest") or manifest_digest(manifest),
        "checks": checks,
        "warnings": warnings,
        "ready": all(c["ok"] for c in checks),
        "service": {
            "host": host_addr, "port": int(port),
            "base_url": f"http://{host_addr}:{int(port)}/v1",
            "health": f"http://{host_addr}:{int(port)}/v1/models",
            "api": ["openai"],
            "api_key_env": "AMIKA_API_KEY",
        },
        "serve": {"command": serve_cmd, "env": env, "dry_run_command": serve_cmd},
    }


def _write_text(path: Path, text: str, executable: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    if executable:
        try:
            os.chmod(path, 0o755)
        except Exception:
            pass
    return path


def _render_cmd_launcher(plan: dict[str, Any]) -> str:
    cmd = " ".join(f'"{c}"' if " " in str(c) else str(c) for c in plan["serve"]["command"])
    lines = ["@echo off", "setlocal"]
    for k, v in (plan["serve"].get("env") or {}).items():
        lines.append(f'set "{k}={v}"')
    lines += [cmd, "endlocal"]
    return "\r\n".join(lines) + "\r\n"


def _render_sh_launcher(plan: dict[str, Any]) -> str:
    cmd = " ".join("'" + str(c).replace("'", "'\\''") + "'" for c in plan["serve"]["command"])
    lines = ["#!/usr/bin/env sh", "set -eu"]
    for k, v in (plan["serve"].get("env") or {}).items():
        lines.append(f"export {k}='{str(v).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'")
    lines += [f"exec {cmd}", ""]
    return "\n".join(lines)


def _render_systemd_unit(plan: dict[str, Any], manifest: Optional[dict[str, Any]]) -> str:
    env = "\n".join(f"Environment={k}={v}" for k, v in (plan["serve"].get("env") or {}).items())
    exe = plan["serve"]["command"]
    exec_start = " ".join(exe)
    return (
        "[Unit]\n"
        f"Description=AmikaNG {plan['name']} {plan['version']} 自研超模服务\n"
        "After=network.target\n\n"
        "[Service]\nType=simple\n"
        f"WorkingDirectory={plan.get('model_dir') or plan.get('out_dir') or '.'}\n"
        f"{env}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\nRestartSec=3\n\n"
        "[Install]\nWantedBy=default.target\n"
    )


def _render_compose(plan: dict[str, Any], manifest: Optional[dict[str, Any]]) -> str:
    svc = plan["service"]
    model_dir = plan.get("model_dir") or "."
    return (
        "services:\n"
        f"  {plan['name']}:\n"
        "    image: ghcr.io/cxzx/amika-ng:latest\n"
        "    command: [\"python\", \"-m\", \"amika_ng\", \"serve\", \"--host\", \"0.0.0.0\", "
        f"\"--port\", \"{int(svc['port'])}\"]\n"
        "    ports:\n"
        f"      - \"{int(svc['port'])}:{int(svc['port'])}\"\n"
        "    volumes:\n"
        f"      - \"{model_dir}:/models:ro\"\n"
        "    environment:\n"
        f"      AMIKA_DEPLOY_TIER: \"{plan['tier']}\"\n"
        f"      AMIKA_DEPLOY_DEVICE: \"{plan['device']}\"\n"
        "      AMIKA_OFFLINE: \"1\"\n"
        "    restart: unless-stopped\n"
        "    healthcheck:\n"
        f"      test: [\"CMD\", \"python\", \"-c\", \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:{int(svc['port'])}{svc['health']}',timeout=3)\"]\n"
        "      interval: 30s\n      timeout: 5s\n      retries: 3\n"
    )


def write_deployment(
    plan: dict[str, Any],
    out_dir: Optional[str | os.PathLike[str]] = None,
    manifest: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """落盘 deployment.json 与启动器/systemd/compose 模板，返回写入清单。"""
    target = Path(out_dir or plan.get("out_dir") or ".amika-deploy").expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    doc = {"schema": "amika-deploy-apply/v1", "plan": plan, "manifest": manifest}
    if manifest is not None:
        doc["manifest"] = manifest
    f = target / DEPLOYMENT_FILE
    f.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    written.append(str(f))
    written.append(str(_write_text(target / "amika-serve.cmd", _render_cmd_launcher(plan))))
    written.append(str(_write_text(target / "amika-serve.sh", _render_sh_launcher(plan), executable=os.name != "nt")))
    written.append(str(_write_text(target / "amika-ng.service", _render_systemd_unit(plan, manifest))))
    written.append(str(_write_text(target / COMPOSE_FILE, _render_compose(plan, manifest))))
    if manifest is not None:
        mf = target / "manifest.json"
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(str(mf))
    return {"out_dir": str(target), "written": written, "deployment_file": str(f)}


def load_deployment(path: str | os.PathLike[str]) -> dict[str, Any]:
    """加载 deployment.json，兼容直接传目录或文件。"""
    p = Path(path).expanduser()
    if p.is_dir():
        p = p / DEPLOYMENT_FILE
    doc = json.loads(p.read_text(encoding="utf-8"))
    if "plan" not in doc:
        raise ValueError(f"不是有效的部署记录: {p}")
    return doc


def _port_available(host_addr: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host_addr else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host_addr, int(port)))
            return True
        except OSError:
            return False


def doctor_deployment(
    plan: Optional[dict[str, Any]] = None,
    *,
    manifest: Optional[dict[str, Any]] = None,
    model_dir: Optional[str | os.PathLike[str]] = None,
    port: Optional[int] = None,
    host: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """部署自检：Python/NumPy/网关/模型文件/端口/内存/磁盘，返回逐项结果。"""
    checks: list[dict[str, Any]] = []

    def add(cid: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"id": cid, "ok": bool(ok), "required": required, "detail": detail})

    add("python", sys.version_info >= (3, 9), f"Python {platform.python_version()}（要求 >= 3.9）")
    add("numpy", importlib.util.find_spec("numpy") is not None,
        "NumPy 可用" if importlib.util.find_spec("numpy") is not None else "未安装 NumPy（Lite 后备可用）", required=False)
    add("gateway", importlib.util.find_spec("amika_ng.gateway") is not None, "网关模块可导入 amika_ng.gateway")
    host_info = host or probe_host(model_dir or (plan or {}).get("out_dir"))
    svc = (plan or {}).get("service") or {}
    use_port = int(port or svc.get("port") or DEFAULT_PORT)
    use_host = str(svc.get("host") or DEFAULT_HOST)
    try:
        add("port", _port_available(use_host, use_port), f"{use_host}:{use_port} " +
            ("可用" if _port_available(use_host, use_port) else "已被占用"))
    except Exception as exc:
        add("port", False, f"端口检测失败: {exc}")
    if not manifest:
        manifest = None
        if plan and plan.get("out_dir"):
            try:
                doc = load_deployment(plan["out_dir"])
                manifest = doc.get("manifest")
            except Exception:
                manifest = None
    if manifest:
        errs = validate_manifest(manifest, base_dir=model_dir)
        add("manifest", not errs, "清单结构与摘要正常" if not errs else "; ".join(errs))
        hw = manifest.get("hardware") or {}
        add("ram", host_info.get("ram_total_mb", 0) >= int(hw.get("min_ram_mb") or 0),
            f"内存 {host_info.get('ram_total_mb', 0)} MB / 需 {int(hw.get('min_ram_mb') or 0)} MB")
        add("disk", host_info.get("disk_free_mb", 0) >= int(hw.get("min_disk_mb") or 0),
            f"磁盘可用 {host_info.get('disk_free_mb', 0)} MB / 需 {int(hw.get('min_disk_mb') or 0)} MB")
    else:
        add("manifest", plan is not None or bool(model_dir), "未提供清单，仅做环境自检", required=False)
    required_ok = all(c["ok"] for c in checks if c["required"])
    return {
        "schema": "amika-deploy-doctor/v1",
        "ok": required_ok,
        "checks": checks,
        "passed": sum(1 for c in checks if c["ok"]),
        "total": len(checks),
        "host": host_info,
    }


def verify_deployment(deployment_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """校验已落盘部署：清单/摘要/权重文件/启动器是否存在。"""
    root = Path(deployment_dir).expanduser().resolve()
    errors: list[str] = []
    try:
        doc = load_deployment(root)
    except Exception as exc:
        return {"ok": False, "errors": [f"无法读取部署记录: {exc}"], "root": str(root)}
    manifest = doc.get("manifest")
    model_dir = root
    if isinstance(manifest, dict):
        mdir = (doc.get("plan") or {}).get("model_dir")
        if mdir and Path(mdir).is_dir():
            model_dir = Path(mdir)
        errors.extend(validate_manifest(manifest, base_dir=model_dir))
    else:
        errors.append("部署记录缺少 manifest，无法校验权重")
    for name in ("amika-serve.cmd", "amika-serve.sh", "amika-ng.service", COMPOSE_FILE):
        if not (root / name).is_file():
            errors.append(f"缺少生成文件: {name}")
    return {"ok": not errors, "errors": errors, "root": str(root)}


def pull_artifact(
    url: str,
    dest: str | os.PathLike[str],
    *,
    expected_sha256: Optional[str] = None,
    timeout: float = 60.0,
    progress: Optional[Callable[[int, int], None]] = None,
) -> dict[str, Any]:
    """流式下载模型/运行时产物到临时文件，校验 SHA-256 后原子落位。"""
    target = Path(dest).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=str(target.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    h = hashlib.sha256()
    total = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-deploy/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as out:
            length = int(resp.headers.get("Content-Length") or 0)
            while True:
                block = resp.read(1 << 20)
                if not block:
                    break
                out.write(block)
                h.update(block)
                total += len(block)
                if progress:
                    progress(total, length)
        digest = h.hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.lower():
            raise ValueError(f"SHA-256 不匹配: 期望 {expected_sha256}, 实际 {digest}")
        os.replace(tmp, target)
        return {"path": str(target), "bytes": total, "sha256": digest,
                "verified": bool(expected_sha256) and digest.lower() == expected_sha256.lower()}
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def uninstall_deployment(
    deployment_dir: str | os.PathLike[str],
    *,
    purge_model: bool = False,
) -> dict[str, Any]:
    """移除部署生成物；purge_model=True 时按清单删除模型文件。"""
    root = Path(deployment_dir).expanduser().resolve()
    removed: list[str] = []
    errors: list[str] = []
    manifest = None
    model_dir = root
    try:
        doc = load_deployment(root)
        manifest = doc.get("manifest")
        plan_mdir = (doc.get("plan") or {}).get("model_dir")
        if plan_mdir:
            model_dir = Path(plan_mdir)
    except Exception:
        doc = None
    targets = [root / DEPLOYMENT_FILE, root / "manifest.json", *(root / n for n in LAUNCHERS), root / COMPOSE_FILE]
    if purge_model and isinstance(manifest, dict):
        for ent in manifest.get("files") or []:
            if isinstance(ent, dict) and ent.get("name"):
                targets.append(model_dir / ent["name"])
    for p in targets:
        try:
            if p.is_file():
                p.unlink()
                removed.append(str(p))
        except OSError as exc:
            errors.append(f"{p}: {exc}")
    return {"root": str(root), "removed": removed, "errors": errors, "ok": not errors}


def serve_command(deployment_dir: str | os.PathLike[str]) -> list[str]:
    """读取部署记录并返回启动命令（供 CLI --dry-run 或外部进程托管）。"""
    doc = load_deployment(deployment_dir)
    cmd = (((doc.get("plan") or {}).get("serve") or {}).get("command")) or []
    if not cmd:
        raise ValueError("部署记录中没有 serve.command")
    return [str(x) for x in cmd]


def format_plan(plan: dict[str, Any]) -> str:
    """人类可读的计划摘要。"""
    lines = [
        f"Amika 部署计划 · {plan.get('name')} {plan.get('version')}",
        f"  档位: {plan.get('tier')} ({plan.get('tier_label')}) — {plan.get('tier_desc')}",
        f"  设备: {plan.get('device')}（{plan.get('device_reason')}）",
        f"  上下文: {plan.get('context')} tokens · 内存需求: {plan['hardware_need']['ram_mb']} MB · 磁盘需求: {plan['hardware_need']['disk_mb']} MB",
        f"  本机: CPU {plan['host'].get('cpu_count')} 核 / RAM {plan['host'].get('ram_total_mb')} MB / 可用磁盘 {plan['host'].get('disk_free_mb')} MB",
        f"  服务: {plan['service']['base_url']}  (OpenAI 兼容: /v1/models, /v1/chat/completions)",
        f"  就绪: {'是' if plan.get('ready') else '否'}",
    ]
    for c in plan.get("checks") or []:
        lines.append(f"    [{'ok' if c['ok'] else '!!'}] {c['id']}: {c['detail']}")
    for w in plan.get("warnings") or []:
        lines.append(f"    [提示] {w}")
    return "\n".join(lines)


def format_doctor(report: dict[str, Any]) -> str:
    lines = [f"Amika 部署自检: {'通过' if report.get('ok') else '未通过'} ({report.get('passed')}/{report.get('total')})"]
    for c in report.get("checks") or []:
        tag = "ok" if c["ok"] else ("!!" if c.get("required", True) else "--")
        lines.append(f"  [{tag}] {c['id']}: {c['detail']}")
    return "\n".join(lines)