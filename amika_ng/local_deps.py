"""程序目录内自包含依赖挂载与自研能力解析（0.38.0）。

目标：AmikaNG 启动时优先从 *程序目录* 加载随程序分发的运行库与自研模块，
而不是依赖系统环境或联网安装：

  <程序目录>/runtime/pydeps   —— 随程序内置的 NumPy / Windows ML / 音频 / 文档依赖
  <程序目录>/runtime/native   —— 自研底层算子动态库（可选，需显式开启）
  <程序目录>/native/bin       —— 自研 Rust/Go 工程服务二进制
  <程序目录>/amika_ng/selfmodel —— 自研 NumPy/ndarray 主核与统一工具箱

所有函数只使用标准库；即使外部依赖缺失，主核与自研模块仍可直接从程序目录调用。
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Iterable, Optional

_MOUNTED = False
_MOUNT_INFO: dict = {"mounted": False, "roots": [], "dll_dirs": []}

# 主核自身永远随程序目录分发的自研模块（无需第三方包）
SELF_DEVELOPED = (
    "amika_ng.selfmodel.ndcore",
    "amika_ng.selfmodel.nn",
    "amika_ng.selfmodel.model",
    "amika_ng.selfmodel.train",
    "amika_ng.selfmodel.backend",
    "amika_ng.selfmodel.memory_store",
    "amika_ng.selfmodel.ears",
    "amika_ng.selfmodel.sound",
    "amika_ng.selfmodel.eyes",
    "amika_ng.selfmodel.toolbox",
)

# 可选外部依赖：随程序目录分发的 runtime/pydeps 优先，缺失时由自研实现兜底
OPTIONAL_DEPENDENCIES = (
    "numpy",
    "onnxruntime",
    "sounddevice",
    "soundcard",
    "docx",
    "cv2",
    "pypdf",
    "lxml",
    "cffi",
)


def program_root() -> Path:
    """返回程序根目录（AmikaNG 目录），不受当前工作目录影响。"""
    env = str(os.environ.get("AMIKA_HOME") or "").strip()
    if env and Path(env).is_dir():
        return Path(env).resolve()
    return Path(__file__).resolve().parents[1]


def local_roots(root: Optional[Path] = None) -> list[Path]:
    base = Path(root).resolve() if root else program_root()
    candidates = [
        base / "runtime" / "pydeps",
        base / "runtime" / "native",
        base / "native" / "bin",
        base / "runtime",
        base,
    ]
    # 去重并保持程序目录优先顺序
    out: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        key = str(p).lower()
        if key not in seen and p.is_dir():
            seen.add(key)
            out.append(p)
    return out


def _register_dll_dirs(root: Path) -> list[str]:
    dirs: list[Path] = []
    if root.is_dir():
        dirs.append(root)
        for sub in ("numpy.libs", "onnxruntime/capi", "cv2", "lxml", "docx", "pypdf"):
            p = root / sub
            if p.is_dir():
                dirs.append(p)
    added: list[str] = []
    add_dll = getattr(os, "add_dll_directory", None)
    if add_dll is None:
        return added
    for d in dirs:
        try:
            add_dll(str(d))
            added.append(str(d))
        except Exception:
            continue
    return added


def mount_local_runtime(root: Optional[Path] = None) -> dict:
    """把程序目录内的依赖目录挂到 sys.path/DLL 搜索路径最前（幂等）。

    统一委托 ``runtime_deps.mount`` 负责 runtime/pydeps 的 sys.path、DLL 目录与包发现，
    其余程序目录（runtime/native、native/bin 等）只追加到路径末尾，不抢占依赖目录首位。
    """
    global _MOUNTED, _MOUNT_INFO
    roots = local_roots(root)
    pydeps = Path(root).resolve() / "runtime" / "pydeps" if root else program_root() / "runtime" / "pydeps"
    dll_dirs: list[str] = []
    rt_info: dict = {}
    if pydeps.is_dir():
        from . import runtime_deps as _runtime_deps
        rt_info = (_runtime_deps.mount(search=[pydeps.resolve()], force=True)
                   if root is not None else _runtime_deps.mount())
        dll_dirs.extend(rt_info.get("dll_handles") or [])
        # 始终确保程序依赖目录位于 sys.path[0]（测试框架/入口脚本可能再插入其它路径）
        pydeps_s = str(pydeps.resolve())
        while pydeps_s in sys.path:
            sys.path.remove(pydeps_s)
        sys.path.insert(0, pydeps_s)
    for p in roots:
        try:
            if pydeps.is_dir() and p.resolve() == pydeps.resolve():
                continue
        except Exception:
            pass
        s = str(p)
        if s not in sys.path:
            sys.path.append(s)
    if pydeps.is_dir():
        os.environ.setdefault("AMIKA_PYDEPS_DIR", str(pydeps))
    _MOUNTED = True
    _MOUNT_INFO = {
        "mounted": True,
        "roots": [str(p) for p in roots],
        "dll_dirs": sorted(set(dll_dirs)),
        "packages": int(rt_info.get("bundled_count", len(rt_info.get("bundled_packages") or []))),
    }
    return dict(_MOUNT_INFO)


def is_local_module(module) -> bool:
    """模块是否来自程序目录内。"""
    origin = str(getattr(module, "__file__", "") or "")
    if not origin:
        return False
    root = str(program_root()).lower()
    try:
        return str(Path(origin).resolve()).lower().startswith(root)
    except Exception:
        return origin.lower().startswith(root)


def resolve_self_developed() -> dict:
    """直接调用程序目录内的自研主核模块并报告结果。"""
    mount_local_runtime()
    results: dict[str, dict] = {}
    for name in SELF_DEVELOPED:
        try:
            mod = importlib.import_module(name)
            results[name] = {"ok": True, "file": getattr(mod, "__file__", ""), "local": is_local_module(mod)}
        except Exception as exc:
            results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "local": False}
    return results


def dependency_report(names: Optional[Iterable[str]] = None) -> dict:
    """检查依赖来源：程序目录内置 / 自研 / 缺失。"""
    mount_local_runtime()
    wanted = tuple(names) if names else OPTIONAL_DEPENDENCIES
    entries: dict[str, dict] = {}
    for name in wanted:
        try:
            mod = importlib.import_module(name)
            local = is_local_module(mod)
            entries[name] = {
                "available": True,
                "local": local,
                "source": "program_dir" if local else "system_or_self",
                "file": getattr(mod, "__file__", "") or "(namespace)",
            }
        except Exception as exc:
            entries[name] = {
                "available": False,
                "local": False,
                "source": "self_fallback" if name in ("onnxruntime", "sounddevice", "soundcard", "docx", "cv2", "pypdf", "lxml", "cffi") else "missing",
                "error": f"{type(exc).__name__}: {exc}",
            }
    self_dev = resolve_self_developed()
    return {
        "program_root": str(program_root()),
        "runtime": dict(_MOUNT_INFO),
        "dependencies": entries,
        "self_developed": self_dev,
        "self_developed_ok": all(v["ok"] for v in self_dev.values()),
        "local_dependency_count": sum(1 for v in entries.values() if v.get("available") and v.get("local")),
        "missing_required": [k for k in ("numpy",) if not entries.get(k, {}).get("available")],
    }


def ensure_local_ready() -> bool:
    """轻量自检：NumPy 与全部自研主核模块可从程序目录直接调用。"""
    rep = dependency_report(("numpy",))
    return bool(rep["self_developed_ok"] and not rep["missing_required"])