"""本地模型目录与硬件推荐（自研）：按电脑配置推荐并自动下载 / 安装 GGUF 模型。

- ``CATALOG``：经过整理的开源 GGUF 预设（Qwen2.5-Instruct 系列，Apache-2.0），含文件名、分片 URL、体积与门槛；
- ``recommend_model(hw)``：根据独显显存、内存、CPU 线程数选出最合适的预设；
- ``download_model(root, preset, progress=..., log=...)``：下载（支持分片 GGUF）到 ``models/``，原子写入、
  已存在且完整的文件自动跳过，可断点续传（.part）；
- ``installed_presets(root)`` / ``is_installed(root, preset)``：检查哪些预设已完整落盘。

只使用公开的 Hugging Face 开源模型下载地址，不访问任何私有服务。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, Optional

HF = "https://huggingface.co/Qwen"
PER_SHARD_MIN_BYTES = 100 * 1024 * 1024


def _preset(pid: str, name: str, repo: str, files: list[str], size_gb: float, *, params: str, min_vram_gb: float,
            min_ram_gb: float, min_threads: int, cpu_ok: bool, tier: int, description: str) -> dict:
    return {
        "id": pid, "name": name, "family": "qwen2.5", "parameters": params, "quantization": "Q4_K_M",
        "license": "Apache-2.0", "repo": repo, "files": files, "filename": files[0], "size_gb": size_gb,
        "min_vram_gb": min_vram_gb, "min_ram_gb": min_ram_gb, "min_threads": min_threads, "cpu_ok": cpu_ok,
        "tier": tier, "description": description,
        "urls": [f"{HF}/{repo}/resolve/main/{f}" for f in files],
    }


CATALOG: list[dict] = [
    _preset("qwen2.5-0.5b", "Qwen2.5-0.5B Instruct（应急兜底）", "Qwen2.5-0.5B-Instruct-GGUF",
            ["qwen2.5-0.5b-instruct-q4_k_m.gguf"], 0.49, params="0.5B", min_vram_gb=0.0, min_ram_gb=4,
            min_threads=2, cpu_ok=True, tier=1,
            description="超轻量，低配电脑 / 纯 CPU 也能跑；质量有限，只适合兜底。"),
    _preset("qwen2.5-1.5b", "Qwen2.5-1.5B Instruct（均衡入门）", "Qwen2.5-1.5B-Instruct-GGUF",
            ["qwen2.5-1.5b-instruct-q4_k_m.gguf"], 1.07, params="1.5B", min_vram_gb=0.0, min_ram_gb=6,
            min_threads=4, cpu_ok=True, tier=2,
            description="默认入门模型：中英俄翻译、会议纪要够用，3GB 独显可混合加速。"),
    _preset("qwen2.5-3b", "Qwen2.5-3B Instruct（3GB 独显优选）", "Qwen2.5-3B-Instruct-GGUF",
            ["qwen2.5-3b-instruct-q4_k_m.gguf"], 2.10, params="3B", min_vram_gb=2.5, min_ram_gb=8,
            min_threads=4, cpu_ok=True, tier=3,
            description="质量更好，适合 3GB 显存独显（混合推理）或 8GB 以上内存的纯 CPU。"),
    _preset("qwen2.5-7b", "Qwen2.5-7B Instruct（主流独显推荐）", "Qwen2.5-7B-Instruct-GGUF",
            ["qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf", "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf"],
            4.68, params="7B", min_vram_gb=6.0, min_ram_gb=12, min_threads=8, cpu_ok=False, tier=4,
            description="翻译与长文质量明显提升，需要 6GB 以上独显显存（分 2 片下载，llama.cpp 自动拼接）。"),
    _preset("qwen2.5-14b", "Qwen2.5-14B Instruct（高配独显）", "Qwen2.5-14B-Instruct-GGUF",
            ["qwen2.5-14b-instruct-q4_k_m-00001-of-00003.gguf", "qwen2.5-14b-instruct-q4_k_m-00002-of-00003.gguf",
             "qwen2.5-14b-instruct-q4_k_m-00003-of-00003.gguf"], 9.0, params="14B", min_vram_gb=12.0, min_ram_gb=24,
            min_threads=8, cpu_ok=False, tier=5,
            description="高精度翻译与纪要的本地首选，需要 12GB 以上显存（分 3 片下载）。"),
    _preset("qwen2.5-32b", "Qwen2.5-32B Instruct（旗舰独显）", "Qwen2.5-32B-Instruct-GGUF",
            [f"qwen2.5-32b-instruct-q4_k_m-{i:05d}-of-00005.gguf" for i in range(1, 6)], 20.0, params="32B",
            min_vram_gb=24.0, min_ram_gb=32, min_threads=8, cpu_ok=False, tier=6,
            description="接近云端大模型的本地质量，需要 24GB 级显存（分 5 片下载）。"),
]


def by_id(pid: str) -> dict:
    for item in CATALOG:
        if item["id"] == pid:
            return item
    raise KeyError(f"未知模型预设：{pid}（可用：{', '.join(p['id'] for p in CATALOG)}）")


def hardware_summary(hw=None) -> dict:
    """把 HardwareProfile 归一化成推荐用的几个数：显存、内存、线程。"""
    if hw is None:
        try:
            from .hardware import detect_hardware
            hw = detect_hardware()
        except Exception:
            hw = None
    gpu_name, vram_gb = "", 0.0
    try:
        gpu = hw.best_gpu() if hw is not None else None
    except Exception:
        gpu = None
    if gpu is not None:
        gpu_name = str(getattr(gpu, "name", "") or "")
        vram_gb = float(getattr(gpu, "vram_total_mb", 0) or 0) / 1024.0
    ram_gb = float(getattr(hw, "ram_total_mb", 0) or 0) / 1024.0 if hw is not None else 0.0
    threads = int(getattr(hw, "cpu_threads", 0) or 0) if hw is not None else 0
    return {"gpu_name": gpu_name, "vram_gb": round(vram_gb, 1), "ram_gb": round(ram_gb, 1),
            "cpu_threads": threads or (os.cpu_count() or 4)}


def recommend_model(hw=None) -> dict:
    """按配置推荐预设：{'model': preset, 'reason': str, 'hardware': {...}}。"""
    info = hardware_summary(hw)
    vram, ram, threads = info["vram_gb"], info["ram_gb"], info["cpu_threads"]
    if ram <= 0:
        ram = 8.0        # 探测不到内存时按 8GB 保守估计，避免推荐过大的模型
    chosen, why = None, ""
    reason_key, reason_args = "low", {}
    for item in CATALOG:
        if vram > 0 and item["min_vram_gb"] > 0:
            fits = vram + 0.25 >= item["min_vram_gb"] and ram >= item["min_ram_gb"] and threads >= item["min_threads"]
            note = f"独显 {info['gpu_name']}（{vram:.1f} GB 显存）+ {ram:.0f} GB 内存 + {threads} 线程"
            rk, ra = "gpu", {"gpu": info["gpu_name"], "vram": f"{vram:.1f}", "ram": f"{ram:.0f}", "threads": threads}
        elif item["cpu_ok"]:
            # 轻量模型（min_vram=0）：有没有独显都能跑；有独显但显存放不下更大模型时也用它
            fits = ram >= item["min_ram_gb"] and threads >= item["min_threads"]
            if vram > 0:
                note = f"独显 {info['gpu_name']}（{vram:.1f} GB 显存）放不下更大模型，选 {item['parameters']} 轻量型号（{threads} 线程 / {ram:.0f} GB 内存）"
                rk, ra = "gpu_small", {"gpu": info["gpu_name"], "vram": f"{vram:.1f}", "params": item["parameters"],
                                       "threads": threads, "ram": f"{ram:.0f}"}
            else:
                note = f"无可用独显，纯 CPU（{threads} 线程 / {ram:.0f} GB 内存）"
                rk, ra = "cpu", {"threads": threads, "ram": f"{ram:.0f}"}
        else:
            fits = False
            note = ""
            rk, ra = "low", {}
        if fits:
            chosen, why = item, note
            reason_key, reason_args = rk, ra
    if chosen is None:
        chosen = CATALOG[0]
        why = f"配置较低（{threads} 线程 / {ram:.0f} GB 内存），先用最小模型兜底"
        reason_key, reason_args = "low", {"threads": threads, "ram": f"{ram:.0f}"}
    return {"model": chosen, "reason": why, "reason_key": reason_key, "reason_args": reason_args,
            "hardware": info}


def _root(root) -> Path:
    if root is not None:
        return Path(root)
    return Path(__file__).resolve().parents[1]


def model_dir(root=None) -> Path:
    return _root(root) / "models"


def file_paths(root, preset: dict) -> list[Path]:
    folder = model_dir(root)
    return [folder / name for name in preset["files"]]


def is_installed(root, preset: dict) -> bool:
    paths = file_paths(root, preset)
    return bool(paths) and all(p.is_file() and p.stat().st_size >= PER_SHARD_MIN_BYTES for p in paths)


def installed_bytes(root, preset: dict) -> int:
    total = 0
    for p in file_paths(root, preset):
        try:
            total += p.stat().st_size if p.is_file() else 0
        except OSError:
            pass
    return total


def installed_presets(root=None) -> list[str]:
    root = _root(root)
    return [item["id"] for item in CATALOG if is_installed(root, item)]


def disk_free_gb(path=None) -> float:
    try:
        return shutil.disk_usage(str(path or Path.cwd())).free / (1024 ** 3)
    except OSError:
        return 0.0


def download_file_resumable(url: str, dest: Path, *, min_bytes: int = 0, timeout: float = 60.0,
                            progress: Optional[Callable[[int, int], None]] = None) -> Path:
    """带断点续传的单文件下载：已有 .part 时用 Range 续传；完成后原子改名。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size >= max(1, int(min_bytes)):
        return dest
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.is_file() else 0
    headers = {"User-Agent": "AmikaNG-catalog/0.5"}
    if have > 0:
        headers["Range"] = f"bytes={have}-"
    import urllib.request
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            if have > 0 and status != 206:
                have = 0       # 服务器不支持续传，重头下载
            total = int((resp.headers.get("Content-Length") or 0) or 0)
            if status == 206 and resp.headers.get("Content-Range"):
                try:
                    total = int(str(resp.headers.get("Content-Range")).split("/")[-1])
                except ValueError:
                    total = have + total
            mode = "ab" if have > 0 and status == 206 else "wb"
            if mode == "wb":
                have = 0
            with open(part, mode) as fh:
                done = have
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if progress:
                        try:
                            progress(done, total)
                        except Exception:
                            pass
        if part.stat().st_size < int(min_bytes):
            raise RuntimeError(f"下载文件不完整：{dest.name} 仅 {part.stat().st_size} 字节（至少需要 {min_bytes}）")
        os.replace(part, dest)
        return dest
    except Exception:
        # 保留 .part 供下次断点续传；只有文件为零字节时才删除
        try:
            if part.is_file() and part.stat().st_size == 0:
                part.unlink()
        except OSError:
            pass
        raise


def download_model(root, preset: dict, *, progress: Optional[Callable[[int, int], None]] = None,
                   log: Callable[[str], None] = print, timeout: float = 120.0) -> Path:
    """下载预设的全部分片到 ``models/``；返回主分片路径（llama.cpp 加载入口）。"""
    root = _root(root)
    paths = file_paths(root, preset)
    total_expected = int(preset.get("size_gb", 0) * 1e9) or 0
    shard_expected = total_expected // max(1, len(paths)) if total_expected else 0
    for index, (url, dest) in enumerate(zip(preset["urls"], paths), start=1):
        if dest.is_file() and dest.stat().st_size >= PER_SHARD_MIN_BYTES:
            log(f"  [模型] 已存在，跳过 {dest.name}")
            continue
        if progress:
            try:
                progress(0, shard_expected)
            except Exception:
                pass
        log(f"  [模型] 下载 {preset['name']}（{index}/{len(paths)}）：{dest.name}")
        download_file_resumable(url, dest, min_bytes=PER_SHARD_MIN_BYTES, timeout=timeout, progress=progress)
    if not is_installed(root, preset):
        raise RuntimeError(f"模型下载后校验失败：{preset['name']}（{model_dir(root)}）")
    return paths[0]


def ensure_recommended_model(root, hw=None, *, log: Callable[[str], None] = print,
                             progress: Optional[Callable[[int, int], None]] = None,
                             only_if_none: bool = True) -> dict:
    """按电脑配置检查并补装推荐模型；返回 {'model': preset, 'installed': bool, 'path': str, 'reason': str,
    'downloaded': bool}。only_if_none=True 时，只要已有任何完整的目录模型就跳过下载。"""
    root = _root(root)
    rec = recommend_model(hw)
    preset = rec["model"]
    if only_if_none:
        existing = installed_presets(root)
        if existing:
            first = by_id(existing[-1])
            return {"model": first, "installed": True, "downloaded": False, "path": str(file_paths(root, first)[0]),
                    "reason": "已有可用的本地模型，跳过下载"}
    if is_installed(root, preset):
        return {"model": preset, "installed": True, "downloaded": False, "path": str(file_paths(root, preset)[0]),
                "reason": rec["reason"]}
    log(f"  [模型] 按配置推荐：{preset['name']}（{rec['reason']}）")
    path = download_model(root, preset, progress=progress, log=log)
    return {"model": preset, "installed": True, "downloaded": True, "path": str(path), "reason": rec["reason"]}


def set_active_model(config: dict, preset: dict) -> None:
    """把选中的预设写进配置：local.model_id / local.active_model。"""
    local = config.setdefault("local", {})
    local["model_id"] = preset["id"]                      # 目录预设 id（设置界面 / catalog 使用）
    local["active_model"] = Path(preset["files"][0]).stem  # 模型池里的条目名 = GGUF 文件名（去后缀）
    # 如果 local.model_path 指向了另一个具体的 GGUF，切到目录扫描（清空显式路径）
    local["model_path"] = ""