"""磁盘探测与自动换盘保存（0.14.0）。

  * probe_disks()       — 枚举本机全部可用盘符/挂载点，返回容量、剩余空间、使用率、是否可写。
  * StorageGuard        — 保存前检查目标路径所在磁盘剩余空间；低于阈值时自动切换到
                          其它空间充足且可写的磁盘（在其根目录下创建 AmikaNGData/<用途>/…），
                          目标盘空间不足时优先选择剩余空间最大的盘；同盘不改动原有路径。
  * resolve_dir() / resolve_file() — 供各模块保存数据（自研模型、长文书库、5000 本书库、
                          上传附件等）调用的统一入口；配置 storage.enabled=false 可关闭。

配置段（config.json → storage）：
    enabled          默认 true
    min_free_gb      目标盘剩余空间低于该值（GB）即触发换盘，默认 2.0
    reserve_gb       候选盘至少要保留的余量（GB），默认 0.5
    fallback_root    换盘后在其它盘根目录下创建的目录名，默认 "AmikaNGData"
    search_roots     可选：优先尝试的根目录列表（如 ["D:\\\\", "E:\\\\"]），空 = 自动按剩余空间从大到小
"""
from __future__ import annotations
from . import selfwin

import os
import shutil
import string
import sys
import time
import uuid
from pathlib import Path
from typing import Optional

GB = 1024 ** 3

DEFAULT_STORAGE_CONFIG = {
    "enabled": True,
    "min_free_gb": 2.0,
    "reserve_gb": 0.5,
    "fallback_root": "AmikaNGData",
    "search_roots": [],
}

_PROBE_CACHE: dict = {"ts": 0.0, "t": 0.0, "disks": None}


class StorageError(ValueError):
    """存储路径相关错误。"""


# ---------------------------------------------------------------------------- 配置
def storage_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_STORAGE_CONFIG)
    cfg.update((config or {}).get("storage") or {})
    return cfg


def _cfg_disabled() -> bool:
    raw = str(os.environ.get("AMIKA_STORAGE_GUARD") or "").strip().lower()
    return raw in ("0", "off", "false", "no")


# ---------------------------------------------------------------------------- 磁盘枚举
def _posix_mounts() -> list[str]:
    """枚举 POSIX 真实磁盘挂载点（Linux 读 /proc/mounts，macOS 用 / 与 /Volumes，Android 额外含共享存储）。"""
    roots: list[str] = []
    seen: set = set()

    def add(p: str) -> None:
        p = os.path.normpath(p)
        try:
            if p not in seen and os.path.isdir(p) and os.access(p, os.F_OK):
                seen.add(p)
                roots.append(p)
        except OSError:
            pass

    # iOS / iPadOS（a-Shell / Pythonista）：沙盒里只有 App 容器与「文件」目录可写，
    # 没有 /proc/mounts，也看不到其它 App 的存储；枚举当前可写的 HOME / Documents / tmp。
    if sys.platform == "ios" or str(os.environ.get("AMIKA_IOS") or "").strip().lower() in ("1", "true", "yes", "on"):
        home = os.path.expanduser("~")
        for p in (home, os.path.join(home, "Documents"), os.path.join(home, "Library"), os.getcwd()):
            add(p)
        return roots
    if sys.platform == "darwin":
        add("/")
        try:
            for name in sorted(os.listdir("/Volumes")):
                add(os.path.join("/Volumes", name))
        except OSError:
            pass
        return roots
    # Linux / Android
    real_fs = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "reiserfs", "jfs", "vfat", "exfat",
               "ntfs", "ntfs3", "fuseblk", "hfsplus", "apfs", "overlay", "erofs", "squashfs", "ufs", "nfs", "nfs4", "cifs", "smb3"}
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                target, fstype = parts[1], parts[2]
                target = target.replace("\\040", " ")
                if fstype in real_fs:
                    add(target)
    except OSError:
        pass
    # Android / Termux 常见共享存储
    for p in ("/storage/emulated/0", "/sdcard", "/data", os.environ.get("EXTERNAL_STORAGE") or ""):
        if p and os.path.isdir(p):
            add(p)
    add("/")
    # "/" 放最前，其余按路径排序稳定
    roots.sort(key=lambda r: (r != "/", r))
    return roots


def _drive_roots() -> list[str]:
    if sys.platform.startswith("win"):
        roots: list[str] = []
        try:
            mask = int(selfwin.d("kernel32").GetLogicalDrives())
            for i in range(26):
                if mask & (1 << i):
                    root = f"{string.ascii_uppercase[i]}:\\"
                    try:
                        if os.path.exists(root):
                            roots.append(root)
                    except OSError:
                        continue
            return roots
        except Exception:
            pass
        # 回退：仅探测存在的盘符
        for ch in string.ascii_uppercase:
            root = f"{ch}:\\"
            try:
                if os.path.exists(root):
                    roots.append(root)
            except OSError:
                continue
        return roots
    return _posix_mounts() or ["/"]


def _is_writable(root: str) -> bool:
    """实际写一个临时文件来确认该目录可写（Windows 下 os.access 不可靠）。"""
    probe_dir = Path(root) / f".amika_write_test_{uuid.uuid4().hex[:8]}"
    try:
        probe_dir.mkdir(parents=True, exist_ok=True)
        f = probe_dir / "t"
        f.write_text("ok", encoding="utf-8")
        f.unlink()
        probe_dir.rmdir()
        return True
    except Exception:
        try:
            if probe_dir.is_dir():
                shutil.rmtree(probe_dir, ignore_errors=True)
        except Exception:
            pass
        return False


def probe_disks(*, max_age_s: float = 0.0, check_writable: bool = False) -> list[dict]:
    """枚举全部磁盘/挂载点。max_age_s>0 时复用缓存；check_writable=True 会实际试写。"""
    now = time.time()
    if max_age_s > 0 and _PROBE_CACHE["disks"] is not None and (now - _PROBE_CACHE["ts"]) <= max_age_s:
        disks = [dict(d) for d in _PROBE_CACHE["disks"]]
    else:
        disks = []
        for root in _drive_roots():
            try:
                u = shutil.disk_usage(root)
            except OSError:
                continue
            disks.append({
                "root": root,
                "total": int(u.total), "used": int(u.used), "free": int(u.free),
                "total_gb": round(u.total / GB, 1),
                "free_gb": round(u.free / GB, 2),
                "used_pct": round(100.0 * u.used / max(1, u.total), 1),
                "writable": None,
            })
        _PROBE_CACHE.update({"ts": now, "disks": [dict(d) for d in disks]})
    if check_writable:
        for d in disks:
            if d.get("writable") is None:
                d["writable"] = _is_writable(d["root"])
    return disks


def _root_of(path) -> str:
    p = Path(path).expanduser()
    try:
        p = p.resolve()
    except Exception:
        p = p.absolute()
    if sys.platform.startswith("win"):
        drive = os.path.splitdrive(str(p))[0]
        return (drive + "\\") if drive else ""
    # POSIX：取包含该路径的最长挂载点（真实磁盘），否则回退 "/"
    ps = str(p)
    best = "/"
    for m in _drive_roots():
        m = m.rstrip("/") or "/"
        if m == "/" or ps == m or ps.startswith(m + "/"):
            if len(m) > len(best.rstrip("/") or "/") or best == "/":
                if len(m) >= len(best.rstrip("/") or "/"):
                    best = m
    return best


def _same_drive(root_a: str, root_b: str) -> bool:
    a = (root_a or "").rstrip("\\/").lower() or "/"
    b = (root_b or "").rstrip("\\/").lower() or "/"
    return a == b


def _looks_like_file(path: Path) -> bool:
    if path.is_dir():
        return False
    return bool(path.suffix) and path != Path(path.anchor)


def _relocated_path(preferred: Path, purpose: str, root: str, fallback_root: str) -> Path:
    base = Path(root) / (fallback_root or "AmikaNGData")
    purpose_name = (purpose or "data").strip("/\\") or "data"
    if _looks_like_file(preferred):
        return base / (purpose or preferred.parent.name or "data") / preferred.name
    if purpose:
        return base / purpose_name
    return base / preferred.name


def _try_prepare(target: Path, is_file: bool) -> bool:
    d = target.parent if is_file else target
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".amika_write_test_{uuid.uuid4().hex[:8]}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False



class StorageGuard:
    """磁盘空间守卫：目标盘空间不足时自动切换保存到别的盘符。"""

    def __init__(self, config: Optional[dict] = None, *, min_free_bytes: Optional[int] = None,
                 reserve_bytes: Optional[int] = None, fallback_root: Optional[str] = None,
                 search_roots: Optional[list] = None, enabled: Optional[bool] = None,
                 now: Optional[float] = None):
        cfg = storage_cfg(config)
        self.enabled = (cfg.get("enabled", True) is not False) and not _cfg_disabled()
        if enabled is not None:
            self.enabled = bool(enabled) and not _cfg_disabled()
        self.min_free_bytes = int(min_free_bytes if min_free_bytes is not None
                                  else float(cfg.get("min_free_gb") or 0) * GB)
        self.reserve_bytes = int(reserve_bytes if reserve_bytes is not None
                                 else float(cfg.get("reserve_gb") or 0) * GB)
        self.fallback_root = str(fallback_root or cfg.get("fallback_root") or "AmikaNGData")
        self.search_roots = list(search_roots if search_roots is not None else (cfg.get("search_roots") or []))
        # 测试可注入：now=假时间戳只用于记录；保留参数签名稳定

    def disk_for(self, path) -> dict:
        root = _root_of(path)
        try:
            u = shutil.disk_usage(root)
            return {"root": root, "total": int(u.total), "used": int(u.used), "free": int(u.free),
                    "free_gb": round(u.free / GB, 2), "used_pct": round(100.0 * u.used / max(1, u.total), 1)}
        except OSError as exc:
            return {"root": root, "error": f"{type(exc).__name__}: {exc}"}

    def ensure_dir(self, preferred, *, purpose: str = "data", create: bool = True) -> dict:
        """确保目录可用：空间充足 → 原路径；不足 → 自动切换到别的盘符。返回详细信息。"""
        pref = Path(preferred).expanduser()
        try:
            pref = pref.resolve() if pref.exists() else pref.absolute()
        except Exception:
            pref = pref.absolute()
        cur_root = _root_of(pref)
        try:
            cur_free = int(shutil.disk_usage(cur_root).free)
        except OSError:
            cur_free = None
        disk = {"root": cur_root, "free": cur_free,
                "free_gb": round(cur_free / GB, 2) if cur_free is not None else None}
        result = {"path": str(pref), "relocated": False, "reason": "ok", "disk": disk,
                  "min_free_bytes": self.min_free_bytes, "purpose": purpose}
        if not self.enabled or cur_free is None or cur_free >= self.min_free_bytes:
            if create:
                try:
                    pref.mkdir(parents=True, exist_ok=True)
                except Exception:
                    pass
            if cur_free is None:
                result["reason"] = "unknown_space"
            return result
        # 当前盘空间不足 → 找替代盘
        result["reason"] = "insufficient_space"
        result["source_free_gb"] = round(cur_free / GB, 2)
        need = max(self.min_free_bytes, self.reserve_bytes)
        candidates: list[tuple[int, int, str]] = []
        priority = {str(Path(r).absolute()).rstrip("\\/").lower(): i for i, r in enumerate(self.search_roots or [])}
        seen = set()
        for d in probe_disks():
            root = d["root"]
            key = root.rstrip("\\/").lower()
            if key in seen:
                continue
            seen.add(key)
            if _same_drive(root, cur_root):
                continue
            candidates.append((priority.get(key, 10_000), root, int(d["free"])))
        # 1) 优先：满足 need 的盘（按 search_roots 优先级，再按剩余空间从大到小）
        ok = [c for c in candidates if c[2] >= need]
        ok.sort(key=lambda c: (c[0], -c[2]))
        for _prio, root, free in ok:
            target = _relocated_path(pref, purpose, root, self.fallback_root)
            if _try_prepare(target, is_file=False):
                d = next((x for x in probe_disks() if x["root"] == root), {"root": root, "free": free})
                result.update({"path": str(target), "relocated": True, "reason": "insufficient_space",
                               "disk": {"root": root, "free": free, "free_gb": round(free / GB, 2)},
                               "from": str(pref)})
                return result
        # 2) 兜底：剩余空间最大且高于保留余量的盘（即使不到 min_free）
        rest = [c for c in candidates if c[2] > self.reserve_bytes]
        rest.sort(key=lambda c: (c[0], -c[2]))
        for _prio, root, free in rest:
            target = _relocated_path(pref, purpose, root, self.fallback_root)
            if _try_prepare(target, is_file=False):
                result.update({"path": str(target), "relocated": True, "reason": "insufficient_space",
                               "disk": {"root": root, "free": free, "free_gb": round(free / GB, 2)},
                               "from": str(pref), "warning": "alternative drive below min_free_gb"})
                return result
        # 3) 无可用替代盘 → 保留原路径并标记
        if create:
            try:
                pref.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        result["reason"] = "no_alternative_drive"
        return result

    def ensure_file(self, preferred, *, purpose: str = "data") -> dict:
        """确保文件所在目录可用（必要时整体换盘），返回新文件路径。"""
        pref = Path(preferred).expanduser()
        try:
            pref = pref.resolve() if pref.exists() else pref.absolute()
        except Exception:
            pref = pref.absolute()
        parent = pref.parent
        r = self.ensure_dir(parent, purpose=purpose or (parent.name or "data"), create=True)
        if r.get("relocated"):
            new_parent = Path(r["path"])
            new_path = new_parent / pref.name
            r = {**r, "path": str(new_path), "original": str(pref)}
        else:
            r = {**r, "path": str(pref)}
        return r


# ---------------------------------------------------------------------------- 模块统一入口
def resolve_dir(config: Optional[dict], preferred, *, purpose: str = "data", create: bool = True) -> Path:
    """目录解析 + 磁盘守卫：返回最终应使用的目录（可能已换盘）。"""
    if config is None:
        config = {}
    try:
        guard = StorageGuard(config)
        r = guard.ensure_dir(preferred, purpose=purpose, create=create)
        return Path(r["path"])
    except Exception:
        p = Path(preferred).expanduser()
        if create:
            try:
                p.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass
        return p


def resolve_file(config: Optional[dict], preferred, *, purpose: str = "data") -> Path:
    """文件路径解析 + 磁盘守卫（确保父目录可用；必要时换盘）。"""
    if config is None:
        config = {}
    try:
        guard = StorageGuard(config)
        r = guard.ensure_file(preferred, purpose=purpose)
        return Path(r["path"])
    except Exception:
        p = Path(preferred).expanduser()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return p


def storage_summary(config: Optional[dict] = None) -> dict:
    """供 CLI / 设置界面展示：磁盘列表 + 当前阈值配置。"""
    cfg = storage_cfg(config)
    return {"config": cfg, "disks": probe_disks(check_writable=True),
            "min_free_gb": cfg.get("min_free_gb"), "reserve_gb": cfg.get("reserve_gb"),
            "fallback_root": cfg.get("fallback_root")}
