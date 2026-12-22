"""Amika 跨平台自维护 / 安全审计 / 自动升级迭代（0.20.0）—— 纯 Python 标准库，自研实现。

设计参考（仅借鉴公开开源安全/运维软件的能力划分，不引入任何第三方依赖或代码）：
- 文件完整性监控（OSSEC / Wazuh FIM）：SHA-256 基线 + 变更检测
- 恶意特征扫描（ClamAV 思路）：轻量启发式规则（非完整杀毒引擎）
- 系统审计（Lynis / OpenSCAP）：权限、监听端口、配置密钥、环境检查
- 主动加固（UFW / fail2ban 思路）：收紧配置权限、Web 访问口令失败限速（见 webui）
- 自维护 / 自动更新（unattended-upgrades 思路）：临时文件清理、备份、校验和签名验证、回滚
"""
from __future__ import annotations
from . import selfwin

import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Optional

from . import __version__

IS_WIN = os.name == "nt"
PKG_DIR = Path(__file__).resolve().parent
APP_ROOT = PKG_DIR.parent
STATE_REL = "data/selfmaint"
SECURITY_VERSION = "0.20.0"


class SelfMaintError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- 基础工具
def _state_dir(config: Optional[dict] = None) -> Path:
    cfg = _cfg(config)
    custom = cfg.get("state_dir") or os.environ.get("AMIKA_STATE_DIR")
    if custom:
        p = Path(os.path.expanduser(str(custom)))
    else:
        try:
            from . import storage as st
            p = Path(st.resolve_file(config, STATE_REL, purpose="selfmaint"))
        except Exception:
            p = APP_ROOT / STATE_REL
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = Path(tempfile.gettempdir()) / "amika-selfmaint"
        p.mkdir(parents=True, exist_ok=True)
    return p


def _cfg(config: Optional[dict]) -> dict:
    if not isinstance(config, dict):
        return {}
    c = config.get("selfmaint") or config.get("maintenance") or {}
    return c if isinstance(c, dict) else {}


def _update_cfg(config: Optional[dict]) -> dict:
    if not isinstance(config, dict):
        return {}
    u = config.get("update") or {}
    return u if isinstance(u, dict) else {}



def sha256_file(path: str | Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(v or ""))
    out = [int(x) for x in nums[:4]]
    while len(out) < 3:
        out.append(0)
    return tuple(out)


def compare_versions(a: str, b: str) -> int:
    """a>b 返回 1，a<b 返回 -1，相等 0。"""
    va, vb = parse_version(a), parse_version(b)
    return (va > vb) - (va < vb)


def _human_bytes(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.1f} TB"


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


# ---------------------------------------------------------------------------- 系统指标（跨平台）
def memory_info() -> dict:
    """返回 {total_mb, available_mb, percent_used}；不支持时字段为 None。"""
    total = avail = None
    if IS_WIN:
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if selfwin.d("kernel32").GlobalMemoryStatusEx(ctypes.byref(st)):
                total = int(st.ullTotalPhys) / (1024 * 1024)
                avail = int(st.ullAvailPhys) / (1024 * 1024)
        except Exception:
            pass
    elif Path("/proc/meminfo").exists():
        try:
            vals = {}
            for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    vals[k.strip()] = v.strip()
            def kb(key):
                m = re.search(r"(\d+)", vals.get(key, ""))
                return int(m.group(1)) / 1024.0 if m else None
            total = kb("MemTotal")
            avail = kb("MemAvailable")
            if avail is None:
                free = kb("MemFree") or 0
                buffers = kb("Buffers") or 0
                cached = kb("Cached") or 0
                avail = free + buffers + cached
        except Exception:
            pass
    else:
        try:
            total_b = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
            total = total_b / (1024 * 1024)
        except Exception:
            pass
    out: dict[str, Any] = {"total_mb": round(total, 1) if total else None,
                           "available_mb": round(avail, 1) if avail else None,
                           "percent_used": None}
    if total and avail is not None:
        out["percent_used"] = round((1 - avail / total) * 100, 1)
    return out


def cpu_info() -> dict:
    load = None
    try:
        if hasattr(os, "getloadavg"):
            load = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        load = None
    return {"logical_cores": os.cpu_count(), "loadavg": load, "machine": platform.machine()}


def _dir_size(path: Path, *, max_files: int = 4000) -> int:
    total = n = 0
    try:
        if not path.exists():
            return 0
        for root, _dirs, files in os.walk(path):
            for fn in files:
                n += 1
                if n > max_files:
                    return total
                try:
                    total += (Path(root) / fn).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _cleanup_targets(config: Optional[dict]) -> list[tuple[str, Path, int]]:
    """仅限 Amika 自有临时目录：(名称, 路径, 保留天数)。绝不触碰用户目录。"""
    sd = _state_dir(config)
    return [
        ("自助维护临时目录", sd / "tmp", 1),
        ("应用临时目录", APP_ROOT / "data" / "temp", 3),
        ("项目 tmp 目录", APP_ROOT / "tmp", 7),
    ]


# ---------------------------------------------------------------------------- 维护
def check_environment(config: Optional[dict] = None) -> dict:
    """检查运行环境：Python、平台、磁盘、内存、配置、数据目录可写性、核心模块。"""
    issues: list[dict] = []
    ok_items: list[str] = []
    py_ok = sys.version_info >= (3, 9)
    if py_ok:
        ok_items.append(f"Python {platform.python_version()}")
    else:
        issues.append({"severity": "error", "item": "python", "message": f"Python 版本过低：{platform.python_version()}（需要 ≥ 3.9）"})
    try:
        from . import platforms as pl
        p = pl.detect_platform()
        plat = {"os": p.get("os"), "os_label": p.get("os_label"), "arch": p.get("arch"), "distro": p.get("distro_name")}
    except Exception:
        plat = {"os": sys.platform, "os_label": sys.platform, "arch": platform.machine(), "distro": ""}
    disks = []
    try:
        from . import storage as st
        disks = st.probe_disks()
    except Exception:
        pass
    low_free = [d for d in disks if float(d.get("free_gb") or 0) < 1.0]
    if low_free:
        issues.append({"severity": "warning", "item": "disk",
                       "message": "以下磁盘剩余不足 1 GB：" + "、".join(f"{d.get('drive')}({d.get('free_gb')}GB)" for d in low_free[:5])})
    elif disks:
        ok_items.append(f"磁盘 {len(disks)} 个，最高可用 {max(float(d.get('free_gb') or 0) for d in disks):.1f} GB")
    mem = memory_info()
    if mem.get("percent_used") is not None and mem["percent_used"] >= 95:
        issues.append({"severity": "warning", "item": "memory", "message": f"内存占用过高（{mem['percent_used']}%）"})
    elif mem.get("percent_used") is not None:
        ok_items.append(f"内存占用 {mem['percent_used']}%")
    # 数据目录可写
    writable = True
    try:
        sd = _state_dir(config)
        t = sd / f".writetest-{os.getpid()}"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
    except Exception as exc:
        writable = False
        issues.append({"severity": "error", "item": "state_dir", "message": f"自助维护目录不可写：{exc}"})
    if writable:
        ok_items.append("数据目录可写")
    # 核心模块
    missing = [m for m in ("cli.py", "platforms.py", "npu.py", "storage.py", "attachments.py", "digitalhuman.py", "smarthome.py")
               if not (PKG_DIR / m).exists()]
    if missing:
        issues.append({"severity": "error", "item": "package", "message": f"核心模块缺失：{', '.join(missing)}"})
    else:
        ok_items.append("核心模块完整")
    # 配置合法性（仅当传入且带路径）
    cfg_path = (config or {}).get("_config_path") if isinstance(config, dict) else None
    if cfg_path:
        try:
            json.loads(Path(cfg_path).read_text(encoding="utf-8"))
            ok_items.append("配置文件为合法 JSON")
        except Exception as exc:
            issues.append({"severity": "error", "item": "config", "message": f"配置文件解析失败：{exc}"})
    return {"ok": not any(i["severity"] == "error" for i in issues), "platform": plat,
            "python": platform.python_version(), "disks": [{"drive": d.get("drive"), "free_gb": d.get("free_gb"),
                                                             "total_gb": d.get("total_gb")} for d in disks[:8]],
            "memory": mem, "cpu": cpu_info(), "issues": issues, "ok_items": ok_items}


def cache_usage(config: Optional[dict] = None) -> dict:
    items = []
    total = 0
    for name, path, days in _cleanup_targets(config):
        sz = _dir_size(path)
        total += sz
        items.append({"name": name, "path": str(path), "size_bytes": sz, "size": _human_bytes(sz), "keep_days": days})
    try:
        backups = _state_dir(config) / "backups"
        bsz = _dir_size(backups)
        items.append({"name": "备份", "path": str(backups), "size_bytes": bsz, "size": _human_bytes(bsz), "keep_days": 30})
    except Exception:
        pass
    return {"total_bytes": total, "total": _human_bytes(total), "items": items}


def clean_temp(config: Optional[dict] = None, *, days: Optional[int] = None, dry_run: bool = True) -> dict:
    """清理 Amika 自有临时目录中过期的普通文件（不跟随符号链接）。"""
    removed: list[str] = []
    freed = 0
    errors: list[str] = []
    now = time.time()
    for name, path, keep_days in _cleanup_targets(config):
        keep = int(days) if days is not None else int(keep_days)
        cutoff = now - keep * 86400
        if not path.exists():
            continue
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
            for fn in files:
                fp = Path(root) / fn
                try:
                    if fp.is_symlink() or not fp.is_file():
                        continue
                    stt = fp.stat()
                    if stt.st_mtime > cutoff:
                        continue
                    if not dry_run:
                        fp.unlink()
                    removed.append(str(fp))
                    freed += stt.st_size
                except OSError as exc:
                    errors.append(f"{fp}: {exc}")
    return {"ok": not errors, "dry_run": bool(dry_run), "removed": len(removed), "freed_bytes": freed,
            "freed": _human_bytes(freed), "files": removed[:100], "errors": errors}


def repair_environment(config: Optional[dict] = None, *, apply: bool = False) -> dict:
    """创建/修复 Amika 自有目录结构，并在 POSIX 上收紧状态目录权限。"""
    sd = _state_dir(config)
    dirs = [sd, sd / "backups", sd / "updates", sd / "tmp",
            APP_ROOT / "data", APP_ROOT / "data" / "temp", APP_ROOT / "logs"]
    actions: list[str] = []
    for d in dirs:
        if not d.exists():
            actions.append(f"创建目录 {d}")
            if apply:
                try:
                    d.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    actions.append(f"失败：{d}：{exc}")
    if not IS_WIN and apply:
        try:
            os.chmod(sd, 0o700)
            actions.append(f"权限收紧 {sd} → 700")
        except OSError:
            pass
    return {"ok": True, "apply": bool(apply), "actions": actions, "state_dir": str(sd)}


def backup_app(config: Optional[dict] = None, *, dest: Optional[str | Path] = None,
               include_data: bool = True, max_total_mb: int = 500) -> dict:
    """打包程序源码与必要数据为 zip 备份；大文件（模型/安装包）自动跳过。"""
    try:
        sd = _state_dir(config)
        bdir = Path(dest) if dest else sd / "backups"
        if bdir.suffix.lower() == ".zip":
            zpath = bdir
            bdir.parent.mkdir(parents=True, exist_ok=True)
        else:
            bdir.mkdir(parents=True, exist_ok=True)
            zpath = bdir / f"AmikaNG-backup-{__version__}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        max_bytes = max_total_mb * 1024 * 1024
        skip_suffix = {".exe", ".msi", ".msix", ".deb", ".rpm", ".apk", ".ipa", ".whl", ".bin", ".gguf", ".onnx"}
        skip_dirs = {"__pycache__", ".pytest_cache", ".git", "build", "dist", "runtime", "output", "node_modules"}
        count = 0
        written = 0
        skipped_large = 0
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            roots = [PKG_DIR]
            extras = [APP_ROOT / "README.md", APP_ROOT / "config.example.json", APP_ROOT / "pyproject.toml"]
            for p in extras:
                if p.exists() and p.is_file():
                    zf.write(p, p.relative_to(APP_ROOT).as_posix())
                    count += 1
                    written += p.stat().st_size
            if include_data:
                ddir = APP_ROOT / "data"
                if ddir.exists():
                    for root, dirs, files in os.walk(ddir, followlinks=False):
                        dirs[:] = [d for d in dirs if d not in skip_dirs and not (Path(root) / d).is_symlink()]
                        for fn in files:
                            fp = Path(root) / fn
                            try:
                                if fp.is_symlink() or not fp.is_file():
                                    continue
                                if fp.suffix.lower() in skip_suffix or fp.stat().st_size > 100 * 1024 * 1024:
                                    skipped_large += 1
                                    continue
                                if written + fp.stat().st_size > max_bytes:
                                    skipped_large += 1
                                    continue
                                zf.write(fp, fp.relative_to(APP_ROOT).as_posix())
                                count += 1
                                written += fp.stat().st_size
                            except OSError:
                                continue
            for root, dirs, files in os.walk(PKG_DIR, followlinks=False):
                dirs[:] = [d for d in dirs if d not in skip_dirs]
                for fn in files:
                    fp = Path(root) / fn
                    if fp.suffix.lower() in (".pyc", ".pyo"):
                        continue
                    try:
                        if written + fp.stat().st_size > max_bytes:
                            skipped_large += 1
                            continue
                        zf.write(fp, ("amika_ng/" + fp.relative_to(PKG_DIR).as_posix()))
                        count += 1
                        written += fp.stat().st_size
                    except OSError:
                        continue
        return {"ok": True, "path": str(zpath), "files": count, "size_bytes": zpath.stat().st_size,
                "size": _human_bytes(zpath.stat().st_size), "skipped_large": skipped_large,
                "sha256": sha256_file(zpath)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def maintenance_report(config: Optional[dict] = None, *, save: bool = True) -> dict:
    env = check_environment(config)
    cache = cache_usage(config)
    recs: list[str] = []
    for it in env.get("issues", []):
        recs.append(it["message"])
    if cache["total_bytes"] > 200 * 1024 * 1024:
        recs.append("临时/备份占用较大，可运行 `amika-ng maintain clean` 清理过期临时文件")
    if env.get("ok"):
        recs.append("环境检查通过，暂无必须修复项")
    rep = {"ok": bool(env.get("ok")), "version": __version__, "time": int(time.time()),
           "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "environment": env, "cache": cache,
           "recommendations": recs}
    if save:
        try:
            sd = _state_dir(config)
            (sd / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
            _record(config, "maintain_check", {"ok": rep["ok"]})
        except Exception:
            pass
    return rep


def _record(config: Optional[dict], op: str, info: dict) -> None:
    try:
        sd = _state_dir(config)
        with open(sd / "history.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": int(time.time()), "op": op, "info": info}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def history(config: Optional[dict] = None, limit: int = 20) -> list[dict]:
    p = _state_dir(config) / "history.jsonl"
    if not p.exists():
        return []
    out = []
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-int(limit):]:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    except OSError:
        pass
    return out


# ---------------------------------------------------------------------------- 安全：完整性 / 扫描 / 审计
def integrity_baseline(config: Optional[dict] = None, *, force: bool = False,
                       root: Optional[str | Path] = None) -> dict:
    """建立/读取 amika_ng 包文件 SHA-256 基线（FIM）。"""
    root = Path(root) if root else PKG_DIR
    sd = _state_dir(config)
    base_path = sd / "integrity.json"
    if base_path.exists() and not force:
        try:
            data = json.loads(base_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("files"), dict):
                data["ok"] = True
                data["existing"] = True
                return data
        except Exception:
            pass
    files: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".py", ".json", ".sh", ".ps1", ".yaml", ".yml", ".md"):
            continue
        if any(part in ("__pycache__", ".pytest_cache") for part in p.parts):
            continue
        try:
            files[p.relative_to(root).as_posix()] = sha256_file(p)
        except OSError:
            continue
    data = {"ok": True, "version": __version__, "created_at": int(time.time()),
            "root": str(root), "files": files}
    base_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _record(config, "security_baseline", {"files": len(files)})
    return data


def verify_integrity(config: Optional[dict] = None, *, root: Optional[str | Path] = None) -> dict:
    """对比当前文件与完整性基线，检测篡改/缺失/新增。"""
    root = Path(root) if root else PKG_DIR
    sd = _state_dir(config)
    base_path = sd / "integrity.json"
    created = False
    if not base_path.exists():
        integrity_baseline(config, force=True, root=root)
        created = True
    try:
        data = json.loads(base_path.read_text(encoding="utf-8"))
        base = data.get("files") or {}
    except Exception as exc:
        return {"ok": False, "error": f"基线损坏：{exc}"}
    current: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".py", ".json", ".sh", ".ps1", ".yaml", ".yml", ".md"):
            continue
        if any(part in ("__pycache__", ".pytest_cache") for part in p.parts):
            continue
        try:
            current[p.relative_to(root).as_posix()] = sha256_file(p)
        except OSError:
            continue
    changed = sorted(k for k in base if k in current and current[k] != base[k])
    missing = sorted(k for k in base if k not in current)
    added = sorted(k for k in current if k not in base)
    return {"ok": not (changed or missing), "created_baseline": created, "baseline_version": data.get("version"),
            "files": len(current), "changed": changed, "missing": missing, "added": added}


# 启发式规则（不是完整杀毒引擎，只做高风险特征提示）
_THREAT_RULES: list[tuple[str, str, str]] = [
    ("EICAR_TEST", "high", r"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"),
    ("POWERSHELL_ENCODED", "medium", r"(?i)powershell(?:\.exe)?[^\n]{0,80}-enc(?:odedcommand)?\b"),
    ("REMOTE_PIPE_SHELL", "high", r"(?i)(curl|wget)[^\n|]{0,120}\|\s*(?:ba)?sh\b"),
    ("REVERSE_SHELL_DEV_TCP", "high", r"/dev/tcp/[^\s/]+/\d+"),
    ("NETCAT_EXEC", "medium", r"(?i)\bnc\b[^\n]{0,40}\s-e\s"),
    ("DESTRUCTIVE_RM", "high", r"rm\s+-rf\s+/(?:\s|$|\*)"),
    ("HIDDEN_EXEC_IN_DATA", "medium", r"(?i)(?:data|tmp)[/\\][^\n]{0,80}\.(?:exe|scr|bat|cmd|ps1|sh)\b"),
]
_SKIP_SCAN_DIRS = {"__pycache__", ".git", "build", "dist", "runtime", "output", "node_modules", ".pytest_cache"}
_SKIP_SCAN_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".zip", ".gz", ".whl", ".exe", ".msi", ".onnx", ".bin", ".gguf", ".pyc", ".db", ".sqlite"}


def scan_text_threats(text: str) -> list[dict]:
    out = []
    for rule, severity, pat in _THREAT_RULES:
        for m in re.finditer(pat, str(text or "")):
            line_no = str(text)[:m.start()].count("\n") + 1
            out.append({"rule": rule, "severity": severity, "line": line_no, "match": m.group(0)[:120]})
            break
    return out


def scan_path(path: Optional[str | Path] = None, *, recursive: bool = True, max_files: int = 3000) -> dict:
    """对指定目录进行轻量特征扫描 + 可疑可执行文件/双扩展名检查。"""
    root = Path(path) if path else PKG_DIR
    findings: list[dict] = []
    scanned = 0
    if not root.exists():
        return {"ok": True, "root": str(root), "scanned": 0, "findings": [], "files": []}
    walker = os.walk(root, followlinks=False) if recursive else [(str(root), [], [p.name for p in root.iterdir()] if root.is_dir() else [])]
    for cur, dirs, files in walker:
        dirs[:] = [d for d in dirs if d not in _SKIP_SCAN_DIRS]
        for fn in files:
            fp = Path(cur) / fn
            try:
                if fp.is_symlink() or not fp.is_file():
                    continue
                size0 = fp.stat().st_size
            except OSError:
                continue
            lower0 = fn.lower()
            if re.search(r"\.(pdf|docx?|xlsx?|pptx?|jpg|png|txt|mp4)\.(exe|scr|bat|cmd|ps1|sh|vbs|js)$", lower0):
                findings.append({"path": fp.relative_to(root).as_posix(), "rule": "DOUBLE_EXTENSION", "severity": "high", "match": fn})
            if size0 > 4 * 1024 * 1024 or fp.suffix.lower() in _SKIP_SCAN_EXT:
                continue
            scanned += 1
            if scanned > max_files:
                break
            rel = fp.relative_to(root).as_posix()
            lower = fn.lower()
            if re.search(r"\.(pdf|docx?|xlsx?|pptx?|jpg|png|txt|mp4)\.(exe|scr|bat|cmd|ps1|sh|vbs|js)$", lower):
                findings.append({"path": rel, "rule": "DOUBLE_EXTENSION", "severity": "high", "match": fn})
            try:
                raw = fp.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:2048]:
                continue
            text = raw.decode("utf-8", "replace")
            for hit in scan_text_threats(text):
                hit["path"] = rel
                findings.append(hit)
        if scanned > max_files:
            break
    return {"ok": not any(f["severity"] == "high" for f in findings), "root": str(root),
            "scanned": scanned, "findings": findings, "high": len([f for f in findings if f["severity"] == "high"])}


def check_permissions(config: Optional[dict] = None) -> dict:
    """POSIX：检查配置/状态文件是否对组或其他用户可读写。Windows 返回说明（ACL 由系统管理）。"""
    items: list[dict] = []
    if IS_WIN:
        return {"ok": True, "platform": "windows", "issues": [], "note": "Windows 使用 NTFS ACL，建议将配置目录放在用户目录下"}
    candidates = []
    cfg_path = (config or {}).get("_config_path") if isinstance(config, dict) else None
    if cfg_path:
        candidates.append(Path(cfg_path))
    for p in (APP_ROOT / "config.json", APP_ROOT / "data" / "config.json"):
        if p.exists():
            candidates.append(p)
    sd = _state_dir(config)
    for p in (sd / "integrity.json", sd / "update.json"):
        if p.exists():
            candidates.append(p)
    seen = set()
    for p in candidates:
        rp = str(p.resolve())
        if rp in seen or not p.exists():
            continue
        seen.add(rp)
        try:
            mode = stat.S_IMODE(p.stat().st_mode)
        except OSError:
            continue
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            items.append({"path": str(p), "mode": oct(mode), "severity": "warning",
                          "message": "文件对组/其他用户可访问，建议 chmod 600"})
    return {"ok": not items, "platform": "posix", "issues": items}


def check_listening_ports() -> dict:
    """读取系统监听端口，标出可能暴露到公网的端口（仅提示，不自动改防火墙）。"""
    rows: list[dict] = []
    risky_ports = {21, 22, 23, 80, 443, 445, 5900, 3389, 5800, 8765}
    try:
        if IS_WIN:
            cp = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=8,
                                encoding="utf-8", errors="replace")
            for line in cp.stdout.splitlines():
                m = re.match(r"\s*TCP\s+(\S+):(\d+)\s+(\S+)\s+(\S+)\s+(\d+)\s*$", line)
                if m and m.group(4).upper() == "LISTENING":
                    addr, port = m.group(1), int(m.group(2))
                    rows.append({"addr": addr, "port": port, "pid": int(m.group(5))})
        else:
            cmd = ["ss", "-ltnH"] if _which("ss") else ["netstat", "-an"]
            cp = subprocess.run(cmd, capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace")
            for line in cp.stdout.splitlines():
                if _which("ss") and "LISTEN" in line:
                    m = re.search(r"(\S+):(\d+)\s", line)
                    if m:
                        rows.append({"addr": m.group(1), "port": int(m.group(2)), "pid": None})
                elif not _which("ss") and "Listen" in line:
                    m = re.search(r"(\S+)\.(\d+)\s+", line)
                    if m:
                        rows.append({"addr": m.group(1), "port": int(m.group(2)), "pid": None})
    except Exception as exc:
        return {"ok": True, "ports": [], "exposed": [], "note": f"无法读取端口：{exc}"}
    exposed = []
    for r in rows:
        if r["addr"] in ("0.0.0.0", "*", "::", "[::]") or r["port"] in risky_ports:
            if r["port"] in risky_ports:
                exposed.append(r)
    return {"ok": True, "ports": rows[:80], "exposed": exposed,
            "warning": [f"监听 {r['addr']}:{r['port']}（暴露在非回环地址或敏感端口，请确认是否需要防火墙放行）"
                        for r in rows if r["addr"] in ("0.0.0.0", "*", "::", "[::]")][:12]}


def security_audit(config: Optional[dict] = None, *, full_scan: bool = False) -> dict:
    """安全审计：完整性、权限、敏感配置、监听端口、轻量特征扫描。"""
    findings: list[dict] = []
    try:
        integ = integrity_baseline(config)
        ver = verify_integrity(config)
        if ver.get("changed") or ver.get("missing"):
            for f in ver.get("changed", []):
                findings.append({"severity": "high", "item": "integrity", "message": f"文件被修改：{f}"})
            for f in ver.get("missing", []):
                findings.append({"severity": "warning", "item": "integrity", "message": f"文件缺失：{f}"})
        integ_status = {"ok": bool(ver.get("ok")), "changed": ver.get("changed", []), "missing": ver.get("missing", []),
                        "added": ver.get("added", []), "files": ver.get("files")}
    except Exception as exc:
        integ_status = {"ok": False, "error": str(exc)}
        findings.append({"severity": "warning", "item": "integrity", "message": f"完整性检查失败：{exc}"})
    perms = check_permissions(config)
    for it in perms.get("issues", []):
        findings.append({"severity": it.get("severity", "warning"), "item": "permissions", "message": it.get("message")})
    # 配置敏感信息
    cfg_notes = []
    if isinstance(config, dict):
        sh_cfg = config.get("smarthome") if isinstance(config.get("smarthome"), dict) else {}
        if sh_cfg.get("ha_token"):
            cfg_notes.append("config 中保存了 Home Assistant token：请确保文件仅当前用户可读（POSIX 600 / Windows 用户目录 ACL）")
        upd = _update_cfg(config)
        if upd.get("feed_url"):
            cfg_notes.append("已配置自动更新源：" + str(upd.get("feed_url")))
            if not (upd.get("signing_key") or os.environ.get("AMIKA_UPDATE_KEY")):
                cfg_notes.append("未配置更新签名密钥（update.signing_key / AMIKA_UPDATE_KEY），仅依赖 SHA-256 校验")
        web = config.get("webui") if isinstance(config.get("webui"), dict) else {}
        tok = str(web.get("token") or "")
        if tok and len(tok) < 8:
            findings.append({"severity": "warning", "item": "webtoken", "message": "Web 访问口令少于 8 位，建议重新生成"})
        if web.get("lan") and web.get("host") in ("0.0.0.0", "::"):
            findings.append({"severity": "info", "item": "webui", "message": "Web/PWA 已开启局域网监听，请仅在家用可信 Wi-Fi 使用并保留访问口令"})
    ports = check_listening_ports()
    for w in ports.get("warning", []):
        findings.append({"severity": "info", "item": "ports", "message": w})
    scan = {"skipped": True}
    if full_scan:
        scan = scan_path(PKG_DIR, recursive=True)
        for hit in scan.get("findings", [])[:20]:
            findings.append({"severity": "high" if hit.get("severity") == "high" else "warning", "item": "scan",
                             "message": f"{hit.get('path')}:{hit.get('line', 0)} 命中规则 {hit.get('rule')}"})
    summary = {"high": len([f for f in findings if f.get("severity") == "high"]),
               "warning": len([f for f in findings if f.get("severity") == "warning"]),
               "info": len([f for f in findings if f.get("severity") == "info"])}
    out = {"ok": summary["high"] == 0, "version": __version__, "time": int(time.time()),
           "summary": summary, "integrity": integ_status, "permissions": perms,
           "ports": {"count": len(ports.get("ports", [])), "exposed": ports.get("exposed", []), "warning": ports.get("warning", [])},
           "scan": scan, "notes": cfg_notes, "findings": findings}
    try:
        sd = _state_dir(config)
        (sd / "audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        _record(config, "security_audit", summary)
    except Exception:
        pass
    return out


def harden(config: Optional[dict] = None, *, apply: bool = False) -> dict:
    """自研主动加固：创建完整性基线、收紧状态目录/敏感文件权限、修复目录结构。"""
    actions: list[str] = []
    sd = _state_dir(config)
    rep = repair_environment(config, apply=apply)
    actions.extend(rep.get("actions", []))
    if not (sd / "integrity.json").exists():
        actions.append("建立 amika_ng 文件完整性基线（SHA-256）")
        if apply:
            integrity_baseline(config, force=True)
    else:
        actions.append("完整性基线已存在，保持不变（如需重建：security baseline --force）")
    if not IS_WIN and apply:
        for p in [sd, APP_ROOT / "data"]:
            if p.exists():
                try:
                    os.chmod(p, 0o700)
                    actions.append(f"chmod 700 {p}")
                except OSError:
                    pass
    else:
        actions.append("Windows：请确保配置与数据位于用户目录（NTFS ACL 由系统管理）")
    actions.append("防火墙建议（不自动修改系统防火墙）：仅允许可信局域网访问 8765/5800；公网请用反向代理 + HTTPS + 强口令")
    out = {"ok": True, "apply": bool(apply), "actions": actions, "state_dir": str(sd)}
    _record(config, "security_harden", {"apply": bool(apply), "actions": len(actions)})
    return out


# ---------------------------------------------------------------------------- 自动升级（校验 + 暂存 + 原子替换 + 回滚）
def _feed_url(config: Optional[dict]) -> str:
    return str(os.environ.get("AMIKA_UPDATE_FEED") or _update_cfg(config).get("feed_url") or "").strip()


def _signing_key(config: Optional[dict]) -> str:
    return str(os.environ.get("AMIKA_UPDATE_KEY") or _update_cfg(config).get("signing_key") or "").strip()


def _manifest_payload(m: dict) -> str:
    return f"{m.get('version', '')}|{m.get('url', '')}|{m.get('sha256', '')}"


def verify_manifest_signature(manifest: dict, key: str) -> bool:
    sig = str(manifest.get("signature") or "").strip().lower()
    if not sig or not key:
        return not key  # 未配置密钥时不强制
    expect = hmac.new(key.encode("utf-8"), _manifest_payload(manifest).encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expect)


def check_update(config: Optional[dict] = None, *, feed_url: Optional[str] = None, timeout: float = 5.0) -> dict:
    """检查更新源（JSON：{version,url,sha256,notes,...}）；支持 file:// 与 http(s)://。"""
    url = str(feed_url or _feed_url(config)).strip()
    if not url:
        return {"ok": False, "current": __version__, "error": "未配置更新源：请在 config.json → update.feed_url 或环境变量 AMIKA_UPDATE_FEED 设置"}
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https", "file"):
        return {"ok": False, "current": __version__, "error": f"不支持的更新源协议：{scheme}"}
    try:
        with urllib.request.urlopen(url, timeout=float(timeout)) as resp:
            raw = resp.read(1024 * 1024)
        manifest = json.loads(raw.decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("清单必须是 JSON 对象")
    except Exception as exc:
        return {"ok": False, "current": __version__, "error": f"读取更新清单失败：{type(exc).__name__}: {exc}"}
    ver = str(manifest.get("version") or "").strip()
    dl = str(manifest.get("url") or "").strip()
    if not ver or not dl:
        return {"ok": False, "current": __version__, "error": "更新清单缺少 version 或 url"}
    if compare_versions(ver, __version__) <= 0:
        return {"ok": True, "current": __version__, "latest": ver, "update_available": False,
                "manifest": manifest, "notes": manifest.get("notes") or "", "message": "已是最新版本"}
    key = _signing_key(config)
    if key and not verify_manifest_signature(manifest, key):
        return {"ok": False, "current": __version__, "latest": ver, "error": "更新清单签名校验失败（HMAC-SHA256）"}
    out = {"ok": True, "current": __version__, "latest": ver, "update_available": True, "manifest": manifest,
           "notes": manifest.get("notes") or "", "sha256": manifest.get("sha256") or "",
           "signed": bool(manifest.get("signature") and key)}
    try:
        sd = _state_dir(config)
        (sd / "update.json").write_text(json.dumps({"checked_at": int(time.time()), **out}, ensure_ascii=False, indent=2), encoding="utf-8")
        _record(config, "update_check", {"latest": ver, "available": True})
    except Exception:
        pass
    return out


def download_update(config: Optional[dict] = None, *, manifest: Optional[dict] = None,
                    dest_dir: Optional[str | Path] = None, timeout: float = 60.0) -> dict:
    """下载更新包到暂存目录，并强制校验 SHA-256。"""
    if manifest is None:
        chk = check_update(config)
        if not chk.get("ok"):
            return {"ok": False, "error": chk.get("error")}
        if not chk.get("update_available"):
            return {"ok": False, "error": "没有可用更新"}
        manifest = chk["manifest"]
    if not isinstance(manifest, dict):
        return {"ok": False, "error": "缺少更新清单"}
    url = str(manifest.get("url") or "").strip()
    want = str(manifest.get("sha256") or "").strip().lower()
    if not url:
        return {"ok": False, "error": "更新清单缺少下载地址"}
    if not re.match(r"^[0-9a-f]{64}$", want):
        return {"ok": False, "error": "更新清单缺少合法 sha256（为防止供应链篡改，拒绝下载）"}
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https", "file"):
        return {"ok": False, "error": f"不支持的下载协议：{scheme}"}
    target_dir = Path(dest_dir) if dest_dir else (_state_dir(config) / "updates")
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = os.path.basename(urllib.parse.urlsplit(url).path) or f"AmikaNG-{manifest.get('version')}.zip"
    fname = re.sub(r"[^A-Za-z0-9._-]", "_", fname)[:120]
    dest = target_dir / fname
    part = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=float(timeout)) as resp, open(part, "wb") as fh:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
        got = sha256_file(part)
        if not hmac.compare_digest(got, want):
            part.unlink(missing_ok=True)
            return {"ok": False, "error": f"SHA-256 校验失败：期望 {want[:16]}… 实际 {got[:16]}…"}
        os.replace(part, dest)
    except Exception as exc:
        try:
            if part.exists():
                part.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "error": f"下载失败：{type(exc).__name__}: {exc}"}
    out = {"ok": True, "path": str(dest), "size_bytes": dest.stat().st_size, "size": _human_bytes(dest.stat().st_size),
           "sha256": want, "verified": True, "version": manifest.get("version"), "manifest": manifest}
    _record(config, "update_download", {"version": manifest.get("version"), "sha256": want})
    return out


def _safe_member_name(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\") or re.match(r"^[A-Za-z]:", name):
        return False
    parts = Path(name.replace("\\", "/")).parts
    return ".." not in parts


def _extract_archive(archive: Path, target: Path, *, max_entries: int = 20000, max_bytes: int = 400 * 1024 * 1024) -> None:
    """安全解压 zip / tar.gz：拒绝绝对路径、..、符号链接与解压炸弹。"""
    if archive.suffix.lower() == ".zip" or archive.suffix.lower() == ".whl":
        with zipfile.ZipFile(archive) as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                raise SelfMaintError("压缩包条目过多")
            total = 0
            for info in infos:
                if not _safe_member_name(info.filename):
                    raise SelfMaintError(f"压缩包包含不安全路径：{info.filename}")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise SelfMaintError(f"压缩包包含符号链接：{info.filename}")
                total += int(info.file_size or 0)
                if total > max_bytes:
                    raise SelfMaintError("压缩包解压后体积超限")
            zf.extractall(target)
    else:
        with tarfile.open(archive, "r:*") as tf:
            members = tf.getmembers()
            if len(members) > max_entries:
                raise SelfMaintError("压缩包条目过多")
            total = 0
            for m in members:
                if not _safe_member_name(m.name):
                    raise SelfMaintError(f"压缩包包含不安全路径：{m.name}")
                if m.issym() or m.islnk() or m.isdev():
                    raise SelfMaintError(f"压缩包包含链接/设备文件：{m.name}")
                total += int(m.size or 0)
                if total > max_bytes:
                    raise SelfMaintError("压缩包解压后体积超限")
            tf.extractall(target, members=members)


def _find_pkg_root(extracted: Path) -> Optional[Path]:
    if (extracted / "amika_ng" / "__init__.py").is_file():
        return extracted
    for p in extracted.rglob("amika_ng/__init__.py"):
        return p.parent.parent
    return None


def _version_in_dir(pkg_dir: Path) -> str:
    try:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (pkg_dir / "__init__.py").read_text(encoding="utf-8"))
        return m.group(1) if m else ""
    except Exception:
        return ""


def apply_update(config: Optional[dict] = None, *, archive_path: Optional[str | Path] = None,
                 manifest: Optional[dict] = None) -> dict:
    """应用暂存的更新包：校验版本 → 安全解压 → 备份当前包 → 原子替换 amika_ng；失败自动恢复。"""
    sd = _state_dir(config)
    downloads = _state_dir(config) / "updates" / "downloads"
    archive: Optional[Path] = Path(archive_path) if archive_path else None
    if archive is None and manifest is not None:
        d = download_update(config, manifest=manifest, dest_dir=sd / "updates")
        if not d.get("ok"):
            return d
        archive = Path(d["path"])
        out_dl = d
    else:
        out_dl = {}
    if archive is None:
        # 选取 updates 目录里最新的压缩包
        cands = sorted([p for p in (sd / "updates").glob("*") if p.suffix.lower() in (".zip", ".whl", ".gz", ".tgz")],
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            return {"ok": False, "error": "没有可应用的更新包；请先运行 `amika-ng update download`"}
        archive = cands[0]
    if not archive.exists() or archive.stat().st_size == 0:
        return {"ok": False, "error": f"更新包不存在或为空：{archive}"}
    archive_sha = sha256_file(archive)
    if manifest is not None:
        want = str(manifest.get("sha256") or "").lower()
        if want and not hmac.compare_digest(archive_sha, want):
            return {"ok": False, "error": "更新包 SHA-256 与清单不一致"}
    staging = Path(tempfile.mkdtemp(prefix="amika-update-"))
    try:
        _extract_archive(archive, staging)
        pkg_root = _find_pkg_root(staging)
        if pkg_root is None:
            return {"ok": False, "error": "更新包内未找到 amika_ng/ 包目录"}
        new_pkg = pkg_root / "amika_ng"
        new_ver = _version_in_dir(new_pkg)
        if not new_ver:
            return {"ok": False, "error": "更新包缺少有效 amika_ng/__init__.py 版本信息"}
        if compare_versions(new_ver, __version__) < 0:
            return {"ok": False, "error": f"拒绝降级：更新包版本 {new_ver} 低于当前 {__version__}"}
        for req in ("cli.py", "platforms.py", "storage.py"):
            if not (new_pkg / req).is_file():
                return {"ok": False, "error": f"更新包不完整：缺少 amika_ng/{req}"}
        # 先复制到与目标同级的暂存目录（确保 rename 原子）
        ts = time.strftime("%Y%m%d-%H%M%S")
        backup_root = sd / "backups"
        backup_root.mkdir(parents=True, exist_ok=True)
        backup_pkg = backup_root / f"pkg-{__version__}-{ts}"
        new_next = PKG_DIR.parent / f".amika_ng.new-{os.getpid()}"
        if new_next.exists():
            shutil.rmtree(new_next, ignore_errors=True)
        shutil.copytree(new_pkg, new_next)
        shutil.copytree(PKG_DIR, backup_pkg)  # 备份当前（含旧版本）
        old_tmp = PKG_DIR.parent / f".amika_ng.old-{os.getpid()}"
        if old_tmp.exists():
            shutil.rmtree(old_tmp, ignore_errors=True)
        swapped = False
        try:
            os.replace(PKG_DIR, old_tmp)
            os.replace(new_next, PKG_DIR)
            swapped = True
        except Exception:
            if not PKG_DIR.exists() and old_tmp.exists():
                os.replace(old_tmp, PKG_DIR)
            raise
        if old_tmp.exists():
            shutil.rmtree(old_tmp, ignore_errors=True)
        meta = {"applied_at": int(time.time()), "from": __version__, "to": new_ver,
                "archive": str(archive), "sha256": archive_sha, "backup": str(backup_pkg)}
        (sd / "update.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        _record(config, "update_apply", meta)
        return {"ok": True, "from": __version__, "to": new_ver, "backup": str(backup_pkg),
                "restart_required": True, "message": f"已更新到 {new_ver}，重启 AmikaNG 后生效（失败可 `update rollback`）",
                "sha256_verified": bool(manifest and manifest.get("sha256")), "swapped": swapped}
    except Exception as exc:
        return {"ok": False, "error": f"应用更新失败：{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def rollback_update(config: Optional[dict] = None) -> dict:
    """回滚到最近一次备份的 amika_ng 包。"""
    sd = _state_dir(config)
    bdir = sd / "backups"
    cands = sorted([p for p in bdir.glob("pkg-*") if (p / "__init__.py").is_file()],
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not cands:
        return {"ok": False, "error": "没有可回滚的包备份"}
    backup = cands[0]
    target_ver = _version_in_dir(backup)
    tmp_next = PKG_DIR.parent / f".amika_ng.rb-{os.getpid()}"
    tmp_old = PKG_DIR.parent / f".amika_ng.rbold-{os.getpid()}"
    try:
        if tmp_next.exists():
            shutil.rmtree(tmp_next, ignore_errors=True)
        shutil.copytree(backup, tmp_next)
        if tmp_old.exists():
            shutil.rmtree(tmp_old, ignore_errors=True)
        os.replace(PKG_DIR, tmp_old)
        os.replace(tmp_next, PKG_DIR)
        shutil.rmtree(tmp_old, ignore_errors=True)
        _record(config, "update_rollback", {"to": target_ver, "backup": str(backup)})
        return {"ok": True, "to": target_ver or "unknown", "backup": str(backup), "restart_required": True,
                "message": f"已回滚到 {target_ver}，重启 AmikaNG 后生效"}
    except Exception as exc:
        if not PKG_DIR.exists() and tmp_old.exists():
            os.replace(tmp_old, PKG_DIR)
        return {"ok": False, "error": f"回滚失败：{type(exc).__name__}: {exc}"}


def auto_upgrade(config: Optional[dict] = None, *, apply: bool = False, feed_url: Optional[str] = None) -> dict:
    """自动升级迭代入口：检查 → 下载（SHA-256 校验）→ 可选应用（备份 + 回滚保护）。"""
    chk = check_update(config, feed_url=feed_url)
    if not chk.get("ok"):
        return {"ok": False, "stage": "check", "error": chk.get("error"), "current": __version__}
    if not chk.get("update_available"):
        return {"ok": True, "stage": "check", "current": __version__, "latest": chk.get("latest"),
                "update_available": False, "message": "已是最新版本"}
    dl = download_update(config, manifest=chk["manifest"])
    if not dl.get("ok"):
        return {"ok": False, "stage": "download", "error": dl.get("error"), "check": chk}
    if not apply:
        return {"ok": True, "stage": "downloaded", "current": __version__, "latest": chk.get("latest"),
                "download": dl, "update_available": True,
                "message": "更新包已下载并通过 SHA-256 校验；运行 `amika-ng update apply` 应用"}
    app = apply_update(config, archive_path=dl["path"], manifest=chk["manifest"])
    if not app.get("ok"):
        return {"ok": False, "stage": "apply", "error": app.get("error"), "download": dl}
    return {"ok": True, "stage": "applied", "current": __version__, "latest": chk.get("latest"),
            "download": dl, "apply": app, "update_available": True}


def update_status(config: Optional[dict] = None) -> dict:
    sd = _state_dir(config)
    last = {}
    try:
        last = json.loads((sd / "update.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    backups = []
    try:
        backups = [p.name for p in sorted((sd / "backups").glob("pkg-*"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]]
    except Exception:
        pass
    return {"ok": True, "current": __version__, "feed_configured": bool(_feed_url(config)),
            "signing_key_configured": bool(_signing_key(config)), "feed_url": _feed_url(config),
            "last": last, "backups": backups, "restart_hint": "包替换后需重启进程生效"}


# ---------------------------------------------------------------------------- 自维护闭环
def self_maintenance_cycle(config: Optional[dict] = None, *, check_updates: bool = False,
                           apply_update: bool = False) -> dict:
    """Amika 自检/自维护闭环：环境体检 → 完整性校验 → 轻量安全审计 → （可选）升级检查，并写入报告。"""
    env = check_environment(config)
    try:
        ver = verify_integrity(config)
    except Exception as exc:
        ver = {"ok": False, "error": str(exc)}
    audit = security_audit(config, full_scan=False)
    upd = {"ok": True, "skipped": True}
    if check_updates or apply_update:
        upd = auto_upgrade(config, apply=apply_update)
    recs = list((maintenance_report(config, save=False) or {}).get("recommendations", []))
    if audit.get("summary", {}).get("high", 0):
        recs.append("存在高危安全告警，请运行 `amika-ng security audit` 查看")
    if not ver.get("ok"):
        recs.append("完整性校验发现变更：如非主动升级，请运行 `amika-ng security audit` 排查")
    if upd.get("update_available"):
        recs.append(f"新版本 {upd.get('latest')} 可用，运行 `amika-ng update auto --apply` 升级")
    out = {"ok": bool(env.get("ok") and ver.get("ok") and not audit.get("summary", {}).get("high")),
           "version": __version__, "time": int(time.time()), "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "environment": {"ok": env.get("ok"), "issues": env.get("issues"), "memory": env.get("memory")},
           "integrity": {"ok": ver.get("ok"), "changed": ver.get("changed", []), "missing": ver.get("missing", [])},
           "security": {"ok": audit.get("ok"), "summary": audit.get("summary"), "notes": audit.get("notes")},
           "update": {"ok": upd.get("ok"), "skipped": upd.get("skipped", False), "available": upd.get("update_available"),
                      "latest": upd.get("latest"), "error": upd.get("error")},
           "recommendations": recs, "self_heal": []}
    # 无风险的自愈：确保必要目录存在（不修改用户配置/不删除用户文件）
    rep = repair_environment(config, apply=True)
    out["self_heal"] = rep.get("actions", [])
    # 0.42.0 生成即归口：自动把 module_inbox 的新功能模块分类放入主核/工具箱（主核可写）
    try:
        from .selfmodel import autoplacement as ap
        out["autoplace"] = ap.auto_place_pending(config, apply=True)
    except Exception as exc:
        out["autoplace"] = {"ok": False, "error": str(exc), "processed": 0}
    try:
        sd = _state_dir(config)
        (sd / "selfcheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        _record(config, "self_maintenance_cycle", {"ok": out["ok"]})
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------- 文本输出
def format_environment(rep: dict) -> str:
    env = rep.get("environment") or rep
    plat = env.get("platform") or {}
    lines = [f"AmikaNG 环境体检（v{env.get('version', __version__)}）",
             f"  系统：{plat.get('os_label', '?')} / {plat.get('arch', '?')} · Python {env.get('python', '?')}",
             f"  内存：{((env.get('memory') or {}).get('percent_used'))}% 已用" if (env.get("memory") or {}).get("percent_used") is not None else "  内存：未知"]
    disks = env.get("disks") or []
    for d in disks[:6]:
        lines.append(f"  磁盘 {d.get('drive')}: 可用 {d.get('free_gb')} GB / 共 {d.get('total_gb')} GB")
    for it in (env.get("issues") or []):
        lines.append(f"  [{it.get('severity')}] {it.get('message')}")
    for rec in (rep.get("recommendations") or []):
        if rec not in [i.get("message") for i in env.get("issues") or []]:
            lines.append(f"  建议：{rec}")
    cache = rep.get("cache")
    if cache:
        lines.append(f"  临时/备份占用：{cache.get('total')}")
    return "\n".join(lines)


def format_security(rep: dict) -> str:
    s = rep.get("summary") or {}
    lines = [f"AmikaNG 安全审计（v{rep.get('version', __version__)}）：高 {s.get('high', 0)} / 警告 {s.get('warning', 0)} / 提示 {s.get('info', 0)}",
             f"  完整性：{'通过' if (rep.get('integrity') or {}).get('ok') else '发现变更'}（文件 {(rep.get('integrity') or {}).get('files', 0)} 个）",
             f"  监听端口：共 {((rep.get('ports') or {}).get('count', 0))} 个"]
    for f in (rep.get("findings") or [])[:20]:
        lines.append(f"  [{f.get('severity')}] {f.get('item')}: {f.get('message')}")
    for n in (rep.get("notes") or []):
        lines.append(f"  说明：{n}")
    if not rep.get("findings"):
        lines.append("  未发现需要处理的高危/警告项")
    return "\n".join(lines)


def format_update(res: dict) -> str:
    if not res.get("ok"):
        return f"更新失败：{res.get('error')}"
    if res.get("stage") == "applied" or res.get("to"):
        return res.get("message") or f"已更新到 {res.get('to')}"
    if res.get("update_available") is False:
        return f"当前 {res.get('current')} 已是最新版本"
    if res.get("update_available"):
        return (f"发现新版本：{res.get('latest')}（当前 {res.get('current')}）\n"
                + (f"  说明：{res.get('notes')}\n" if res.get("notes") else "")
                + "  运行 `amika-ng update auto --apply` 自动下载、校验并应用（失败可回滚）")
    return str(res)


def summary(config: Optional[dict] = None) -> dict:
    sd = _state_dir(config)
    return {"version": __version__, "state_dir": str(sd), "feed_configured": bool(_feed_url(config)),
            "baseline": (sd / "integrity.json").exists(), "last_audit": (sd / "audit.json").exists(),
            "last_selfcheck": (sd / "selfcheck.json").exists()}
