"""把云端 GPU 训练也下放给团队：成员用 `[[gpu:...]]` 自己提交 Kaggle Kernel / 查状态 / 拉产物。

权限：需要 roster.json 里的 `kaggle` 权限（写操作）；`list/status` 这类只读仍要 kaggle，
因为 Kaggle 凭据本身就是团队资产，不对全员开放。

子命令：
  gpu:kernels [条数]        我的 Kernel 列表与最近运行状态
  gpu:status <slug>         单个 Kernel 的运行状态
  gpu:log <slug>           拉最近一次运行的输出文件清单（含日志文件名）
  gpu:output <slug> [目录]  把输出拉到本机目录（默认 team/out/<slug>）
  gpu:push <kernel目录>     提交/更新一个 Kernel（后台跑，回 pid 与日志路径）
  gpu:datasets [条数]       我的数据集列表
  gpu:dataset-create <目录> 上传新 Dataset（目录需含 dataset-metadata.json）
  gpu:dataset-version <目录> | <说明>  更新已有 Dataset 版本
  gpu:version              CLI 版本与账号
  gpu:login-check          验证账号凭据可用（不需要交互登录/老板扫码）

凭据只从 %USERPROFILE%/.kaggle/kaggle.json 或 team/vault/kaggle.txt 取，绝不写日志。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG_DIR = HERE / "logs"
OUT_DIR = HERE / "out"
CLI_TIMEOUT = 150
TAIL = 1500

# Kaggle CLI 装在 3.11；调度器自身可能跑在别的解释器上
PY_CANDIDATES = [
    r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe",
    sys.executable,
]


def _py() -> str:
    for p in PY_CANDIDATES:
        if Path(p).is_file():
            return p
    return sys.executable


def _has_creds() -> bool:
    if (Path(os.path.expanduser("~")) / ".kaggle" / "kaggle.json").is_file():
        return True
    v = HERE / "vault" / "kaggle.txt"
    return v.is_file() and "key" in v.read_text(encoding="utf-8", errors="replace").lower()


def _cli(args: list[str], timeout: int = CLI_TIMEOUT) -> tuple[int, str]:
    cmd = [_py(), "-m", "kaggle", *args]
    try:
        r = subprocess.run(cmd, cwd=str(HERE), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        out = ((r.stdout or "") + (r.stderr or "")).strip()
        return r.returncode, out
    except subprocess.TimeoutExpired:
        return -1, f"[超时] 超过 {timeout} 秒"
    except Exception as e:  # noqa: BLE001
        return -2, f"[启动失败] {type(e).__name__}: {e}"


def _scrub(s: str) -> str:
    """万一 CLII 回显了 key，兜底打码。"""
    s = re.sub(r'("key"\s*:\s*")[^"]+', r"\1***", s)
    return re.sub(r"\b[0-9a-f]{32}\b", "***", s)


def _tail(s: str) -> str:
    return s[-TAIL:] if len(s) > TAIL else s


def run(cmd: str, can=None, tag: str = "", member: str = "") -> str:
    cmd = (cmd or "").strip()
    if not cmd:
        return "### gpu\n[空指令]"
    if can is not None and not can(member, "kaggle"):
        return f"### gpu {cmd}\n[无权限] 需要 kaggle 权限；找墨岩（CTO）开"
    if not _has_creds():
        return f"### gpu {cmd}\n[缺凭据] 没有 ~/.kaggle/kaggle.json 或 team/vault/kaggle.txt"

    parts = cmd.split(None, 2)
    sub = parts[0].lower()
    a1 = parts[1] if len(parts) > 1 else ""
    a2 = parts[2] if len(parts) > 2 else ""

    try:
        if sub in ("version", "whoami", "login-check"):
            rc, out = _cli(["--version"])
            name = "(未知)"
            kj = Path(os.path.expanduser("~")) / ".kaggle" / "kaggle.json"
            if kj.is_file():
                try:
                    name = json.loads(kj.read_text(encoding="utf-8")).get("username") or name
                except Exception:  # noqa: BLE001
                    pass
            msg = f"### gpu {sub}\n账号={name} | CLI={' '.join(_tail(out).split()[:4])}"
            if sub == "login-check":
                rc2, out2 = _cli(["datasets", "list", "-m", "--page-size", "1"])
                msg += f"\n凭据校验 exit={rc2}（0 即可用；已用 ~/.kaggle 或 vault 凭据自动登录，不需要交互）"
            return msg

        if sub == "kernels":
            n = a1 or "10"
            rc, out = _cli(["kernels", "list", "-m", "--page-size", str(int(n))])
            return f"### gpu kernels exit={rc}\n```\n{_tail(_scrub(out)) or '(无输出)'}\n```"

        if sub == "status":
            if not a1:
                return "### gpu status\n[格式] status <owner/slug>"
            rc, out = _cli(["kernels", "status", a1])
            return f"### gpu status {a1} exit={rc}\n```\n{_tail(_scrub(out)) or '(无输出)'}\n```"

        if sub in ("log", "logs"):
            if not a1:
                return "### gpu log\n[格式] log <owner/slug>"
            rc, out = _cli(["kernels", "list", "-m", "--search", a1.split("/")[-1],
                            "--page-size", "5"])
            return (f"### gpu log {a1}\n最近一次运行状态与产物：\n```\n{_tail(_scrub(out))}\n```\n"
                    f"完整日志用 `gpu:output {a1}` 拉到本机再读。")

        if sub == "output":
            if not a1:
                return "### gpu output\n[格式] output <owner/slug> [目标目录]"
            dest = Path(a2) if a2 else (OUT_DIR / a1.replace("/", "_"))
            dest.mkdir(parents=True, exist_ok=True)
            rc, out = _cli(["kernels", "output", a1, "-p", str(dest)], timeout=240)
            files = sorted(p.name for p in dest.glob("*"))[:20]
            return (f"### gpu output {a1} exit={rc}\n目录={dest}\n文件={files}\n"
                    f"```\n{_tail(_scrub(out)) or '(无输出)'}\n```")

        if sub == "datasets":
            n = a1 or "10"
            rc, out = _cli(["datasets", "list", "-m", "--page-size", str(int(n))])
            return f"### gpu datasets exit={rc}\n```\n{_tail(_scrub(out)) or '(无输出)'}\n```"

        if sub in ("dataset-create", "dataset-version"):
            if not a1:
                return (f"### gpu {sub}\n[格式] {sub} <Dataset 目录>"
                        + (" | <版本说明>" if sub == "dataset-version" else ""))
            ddir = Path(a1.strip())
            if not ddir.is_absolute():
                ddir = (HERE / ddir).resolve()
            if not (ddir / "dataset-metadata.json").is_file():
                return (f"### gpu {sub} {a1}\n[缺文件] {ddir / 'dataset-metadata.json'} 不存在。"
                        "需要 id/title/files（目录内实际数据文件）。")
            if sub == "dataset-version":
                if not a2.strip():
                    return "### gpu dataset-version\n[格式] dataset-version <目录> | <版本说明>"
                rc, out = _cli(["datasets", "version", "-p", str(ddir), "-m", a2.strip(),
                                "--dir-mode", "zip"], timeout=400)
            else:
                rc, out = _cli(["datasets", "create", "-p", str(ddir), "--dir-mode", "zip"],
                               timeout=400)
            return f"### gpu {sub} {ddir.name} exit={rc}\n```\n{_tail(_scrub(out)) or '(无输出)'}\n```"

        if sub == "push":
            if not a1:
                return "### gpu push\n[格式] push <kernel 目录，需含 kernel-metadata.json>"
            kdir = Path(a1)
            if not kdir.is_absolute():
                kdir = (HERE / a1).resolve()
            meta = kdir / "kernel-metadata.json"
            if not meta.is_file():
                return (f"### gpu push {a1}\n[缺文件] {meta} 不存在。"
                        f"Kernel 目录必须含 kernel-metadata.json（id/title/code_file/language/"
                        f"kernel_type/enable_gpu/competition_sources 等字段）。")
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            log = LOG_DIR / f"gpu-push-{ts}.log"
            flags = 0
            for nm in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS"):
                flags |= int(getattr(subprocess, "DETACHED_PROCESS" if nm == "DETACHED_PROCESS" else nm, 0) or 0)
            with open(log, "w", encoding="utf-8") as fh:
                p = subprocess.Popen([_py(), "-m", "kaggle", "kernels", "push",
                                      "-p", str(kdir)],
                                     cwd=str(HERE), stdout=fh, stderr=subprocess.STDOUT,
                                     creationflags=flags)
            time.sleep(12)
            alive = p.poll() is None
            body = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
            return (f"### gpu push {kdir.name}\npid={p.pid} 状态={'提交中' if alive else f'已退出({p.poll()})'} "
                    f"日志={log}\n```\n{_tail(_scrub(body)) or '(12 秒内无输出)'}\n```\n"
                    f"跑起来后用 `gpu:status <owner>/<slug>` 看进度，`gpu:output` 拉产物。")

        return (f"### gpu {cmd}\n[不认识的子命令] 支持：version | kernels | datasets | "
                f"status <slug> | log <slug> | output <slug> [目录] | push <目录> | "
                f"dataset-create <目录> | dataset-version <目录> | <说明>")
    except Exception as e:  # noqa: BLE001
        return f"### gpu {cmd}\n[失败] {type(e).__name__}: {str(e)[:200]}"