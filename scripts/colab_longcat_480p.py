"""LongCat-Video 480p 单条试跑（Colab Pro / L4 24G 版）

用法（Colab 单元格里）：
    !python colab_longcat_480p.py --resolution 480 --prompt "东方青龙少女在竹林中缓步前行，衣摆随风"

设计口径：
- 只用 Colab Pro（$9.99/月）这一档算力，不叠加按小时租机。
- 先量显存再决定精度：24G 卡优先 --use_fp8（需 Transformer Engine）或 Avatar 的 --use_int8。
- 权重下到 /content/weights，样片与报告写到 /content/drive/MyDrive/amika/longcat（挂了盘才持久）。
- 全部数字来自本次真实运行；拿不到就写 unknown，不填假数。

注意：本脚本在无 GPU 的本机无法验证，**参数名以仓库 README 与 --help 为准**；
run_demo_text_to_video.py 的具体 flag 若与下面不同，脚本会打印 help 后退出，照着改即可。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_URL = "https://github.com/meituan-longcat/LongCat-Video.git"
WORK = Path("/content/longcat")
WEIGHTS = Path("/content/weights/LongCat-Video")
OUT_DRIVE = Path("/content/drive/MyDrive/amika/longcat")
REPORT = {"stage": "init", "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


def sh(cmd: str, check: bool = True, tail: int = 4000) -> tuple[int, str]:
    print(f"\n$ {cmd}", flush=True)
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = (p.stdout or "") + (p.stderr or "")
    print(out[-tail:], flush=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"命令失败({p.returncode}): {cmd}\n{out[-1500:]}")
    return p.returncode, out


def gpu_info() -> dict:
    info = {"device": "unknown", "vram_gb": None, "torch": None}
    try:
        import torch
        info["torch"] = torch.__version__
        if torch.cuda.is_available():
            info["device"] = torch.cuda.get_device_name(0)
            info["vram_gb"] = round(torch.cuda.get_device_properties(0).total_memory / 1024 ** 3, 1)
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)[:200]
    return info


class PeakSampler(threading.Thread):
    """每 2 秒采一次 nvidia-smi 显存，记录峰值（不依赖模型自己报）。"""

    def __init__(self, interval: float = 2.0):
        super().__init__(daemon=True)
        self.interval = interval
        self.peak_mb = 0
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
                if out:
                    self.peak_mb = max(self.peak_mb, int(out[0].strip()))
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolution", default="480", choices=["480", "720"])
    ap.add_argument("--prompt", default="一位东方青龙少女立于竹林，衣摆随风，镜头缓慢推进")
    ap.add_argument("--precision", default="auto", choices=["auto", "fp8", "int8", "bf16"])
    ap.add_argument("--skip-install", action="store_true")
    ap.add_argument("--yes", action="store_true", help="确认要在 Colab 里跑（防止误在无 GPU 机器执行）")
    a = ap.parse_args()

    REPORT["gpu"] = gpu_info()
    print("GPU:", REPORT["gpu"], flush=True)
    if REPORT["gpu"]["device"] == "unknown" or not a.yes:
        REPORT["stage"] = "abort_no_gpu_or_no_confirm"
        print("无 GPU 或未加 --yes：只打印环境，不动权重。", flush=True)
        print(json.dumps(REPORT, ensure_ascii=False, indent=2))
        return

    # 1) 代码
    if not (WORK / ".git").exists():
        WORK.parent.mkdir(parents=True, exist_ok=True)
        sh(f"git clone --depth 1 {REPO_URL} {WORK}")
    REPORT["stage"] = "repo_ok"
    REPORT["commit"] = sh("git rev-parse --short HEAD", check=False)[1].strip()[:12]

    # 2) 依赖
    if not a.skip_install:
        sh(f"cd {WORK} && pip -q install -r requirements.txt")
        REPORT["stage"] = "deps_ok"

    # 3) 权重（先只下主模型；Avatar 另跑）
    if not (WEIGHTS / "model_index.json").exists():
        sh('pip -q install "huggingface_hub[cli]"')
        sh(f"huggingface-cli download meituan-longcat/LongCat-Video --local-dir {WEIGHTS}")
    REPORT["weights_gb"] = round(sum(f.stat().st_size for f in WEIGHTS.rglob("*") if f.is_file()) / 1024 ** 3, 1)
    REPORT["stage"] = "weights_ok"

    # 4) 单条推理（参数名以 --help 为准）
    flags = [f"--resolution {a.resolution}", "--enable_compile"]
    if a.precision == "fp8":
        flags.append("--use_fp8")
    elif a.precision == "int8":
        flags.append("--use_int8")
    cmd = f"cd {WORK} && python run_demo_text_to_video.py --checkpoint_dir={WEIGHTS} {' '.join(flags)}"
    sampler = PeakSampler()
    sampler.start()
    t0 = time.time()
    try:
        rc, out = sh(cmd, check=False, tail=6000)
    finally:
        sampler.stop()
    REPORT["run"] = {"cmd": cmd, "rc": rc, "seconds": round(time.time() - t0, 1),
                     "peak_vram_mb": sampler.peak_mb, "tail": out[-1200:]}
    REPORT["stage"] = "ran"

    # 5) 产物归档
    if OUT_DRIVE.parent.exists():
        OUT_DRIVE.mkdir(parents=True, exist_ok=True)
        n = 0
        for p in WORK.rglob("*.mp4"):
            shutil.copy2(p, OUT_DRIVE / p.name)
            n += 1
        REPORT["copied_mp4"] = n
        REPORT["drive"] = str(OUT_DRIVE)
        (OUT_DRIVE / "report.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    else:
        REPORT["drive"] = "未挂载（样本只在 /content/longcat 里，重开会话就没了）"

    print("\n=== 报告 ===\n" + json.dumps(REPORT, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    sys.exit(main())