"""自研程序目录依赖加载器（AmikaNG 0.39.3）。

目标：程序所需全部 Python 依赖只从程序目录内的 ``runtime/pydeps`` 加载，
不依赖系统 site-packages、不向宿主机安装任何包、不修改系统环境，并避免与已导入的同名包混用。

加载顺序：
1. ``AMIKA_PROGRAM_DEPS`` / ``AMIKA_PYDEPS_DIR`` 显式目录；
2. 程序根目录（源码根 / 冻结 EXE 目录 / PyInstaller ``_MEIPASS``）下的
   ``runtime/pydeps``、``runtime/site-packages``、``runtime/vendor``；
3. 当前工作目录 ``runtime/pydeps``。

核心规则：
- 清单来自 ``runtime_manifest.json``（安装程序与 bootstrap 共用同一份清单）；
- 依赖目录插入 ``sys.path[0]``，并注册其中全部包/原生 DLL 目录；
- 自动发现 ``runtime/pydeps`` 中所有发行包顶层模块，不依赖硬编码包名；
- 尚未导入的包，由程序目录优先加载；
- 若调用方已提前从系统环境导入某个顶层包，则保留该包及其子模块，不在运行时
  强行卸载替换，避免 C 扩展/子模块新旧混用；
- 所有状态通过 ``status()`` 返回，CLI 可用 ``python -m amika_ng deps`` 查看。
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Optional

_MANIFEST_FILE = Path(__file__).resolve().with_name("runtime_manifest.json")
_FALLBACK_MANIFEST = {
    "schema": 1,
    "policy": "program_dir_first_no_mixed_reload",
    "packages": [
        {"name": "numpy", "module": "numpy", "spec": "numpy>=1.26", "platform": "all", "required": True},
    ],
}
_STATE: dict = {
    "mounted": False, "dir": "", "candidates": [], "dll_handles": [],
    "using_program_packages": [], "system_overrides": [], "missing": [],
    "bundled_packages": [],
}
# 保持 os.add_dll_directory 句柄存活；句柄关闭会注销 DLL 搜索路径。
_DLL_HANDLES: list = []


def manifest() -> dict:
    """读取统一运行时依赖清单（程序目录唯一清单）。"""
    try:
        data = json.loads(_MANIFEST_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("packages"), list):
            return data
    except Exception:
        pass
    return json.loads(json.dumps(_FALLBACK_MANIFEST))


def _platform_key(platform: Optional[str] = None) -> str:
    if platform:
        p = str(platform).lower()
        if p in ("win32", "windows", "win"):
            return "win32"
        if p in ("non-win32", "other", "linux", "darwin", "macos"):
            return "non-win32"
        return p
    return "win32" if sys.platform == "win32" else "non-win32"


def manifest_packages(platform: Optional[str] = None) -> list[dict]:
    """返回当前平台应随程序目录分发的全部依赖条目。"""
    key = _platform_key(platform)
    out: list[dict] = []
    for item in manifest().get("packages", []):
        if not isinstance(item, dict):
            continue
        plat = str(item.get("platform") or "all").lower()
        if plat in ("all", key):
            out.append(dict(item))
    return out


def manifest_specs(platform: Optional[str] = None) -> tuple[str, ...]:
    """返回当前平台依赖的 pip 规格（仅用于 --target 程序目录安装）。"""
    return tuple(str(p.get("spec") or p.get("name") or "").strip()
                 for p in manifest_packages(platform) if (p.get("spec") or p.get("name")))


def manifest_modules(platform: Optional[str] = None) -> tuple[str, ...]:
    """返回当前平台依赖的 import 顶层模块名。"""
    return tuple(str(p.get("module") or p.get("name") or "").strip()
                 for p in manifest_packages(platform) if (p.get("module") or p.get("name")))


def program_root() -> Path:
    """定位程序根目录（源码目录 / 冻结 EXE 目录 / 打包临时目录）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    if getattr(sys, "frozen", False) and sys.executable:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def dependency_candidates() -> list[Path]:
    """返回按优先级排序的程序依赖目录候选。"""
    out: list[Path] = []
    for key in ("AMIKA_PROGRAM_DEPS", "AMIKA_PYDEPS_DIR", "AMIKA_NG_PYDEPS"):
        value = os.environ.get(key, "").strip()
        if value:
            out.append(Path(value).expanduser())
    root = program_root()
    for rel in ("runtime/pydeps", "runtime/site-packages", "runtime/vendor", "pydeps"):
        out.append(root / rel)
    if sys.executable:
        exe_dir = Path(sys.executable).resolve().parent
        out.append(exe_dir / "runtime" / "pydeps")
    if sys.argv and sys.argv[0]:
        out.append(Path(sys.argv[0]).resolve().parent / "runtime" / "pydeps")
    out.append(Path.cwd() / "runtime" / "pydeps")
    seen, result = set(), []
    for p in out:
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(p)
    return result


def _is_dep_dir(path: Path) -> bool:
    if not path.is_dir():
        return False
    markers = ("numpy", "onnxruntime", "sounddevice.py", "soundcard", "docx", "cv2", "reportlab")
    return any((path / m).exists() for m in markers) or any(path.glob("*.dist-info"))


def discover_packages(path: Path) -> list[str]:
    """从目录中的 dist-info/RECORD/top_level 自动发现全部顶层 import 包。"""
    names: set[str] = set()
    try:
        dist_infos = list(path.glob("*.dist-info"))
    except OSError:
        dist_infos = []
    for dist in dist_infos:
        top = dist / "top_level.txt"
        if top.is_file():
            try:
                for line in top.read_text(encoding="utf-8", errors="ignore").splitlines():
                    name = line.strip().split("/")[0].strip()
                    if name and not name.startswith("_") and name not in ("tests", "test"):
                        names.add(name)
                continue
            except Exception:
                pass
        record = dist / "RECORD"
        if not record.is_file():
            continue
        try:
            lines = record.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        for line in lines:
            fname = line.split(",", 1)[0].strip().strip('"').replace("\\", "/")
            parts = [p for p in fname.split("/") if p and p != "."]
            if not parts:
                continue
            head = parts[0]
            if head == ".." or head.endswith((".dist-info", ".data")) or head in ("bin", "Scripts", "share"):
                continue
            if len(parts) == 1 and head.endswith(".py"):
                names.add(head[:-3])
            elif len(parts) > 1 and not head.startswith("_"):
                names.add(head)
    try:
        for p in path.iterdir():
            if p.is_file() and p.suffix == ".py" and p.name != "__init__.py":
                names.add(p.stem)
            elif p.is_dir() and not p.name.endswith((".dist-info", ".libs", "__pycache__")):
                if p.name in ("bin", "share", "Scripts", "_sounddevice_data") or p.name.startswith("_"):
                    continue
                if (p / "__init__.py").is_file() or any(p.glob("*.py")):
                    names.add(p.name)
    except OSError:
        pass
    return sorted(n for n in names
                  if n and not n.startswith("_") and not n.endswith(".libs")
                  and n not in ("__pycache__",))


def _register_dll_dirs(path: Path) -> list[str]:
    dirs: list[Path] = [path]
    seen = {str(path).lower()}
    try:
        for pattern in ("*.libs", "*.dll", "*.pyd", "*.so"):
            for p in path.rglob(pattern):
                d = p if p.is_dir() else p.parent
                key = str(d).lower()
                if key not in seen:
                    seen.add(key)
                    dirs.append(d)
                if len(dirs) >= 128:
                    break
            if len(dirs) >= 128:
                break
    except Exception:
        pass
    registered: list[str] = []
    if hasattr(os, "add_dll_directory"):
        for d in dirs:
            try:
                _DLL_HANDLES.append(os.add_dll_directory(str(d)))
                registered.append(str(d))
            except Exception:
                pass
    return registered


def _origin(path: str) -> str:
    return str(Path(path).resolve()) if path else ""


def _module_origin(mod) -> str:
    f = str(getattr(mod, "__file__", "") or "")
    if f:
        return _origin(f)
    for entry in list(getattr(mod, "__path__", []) or []):
        if entry:
            return _origin(str(entry))
    return ""


def _inside(origin: str, root: str) -> bool:
    if not origin or not root:
        return False
    try:
        return os.path.commonpath([origin.lower(), root.lower()]) == root.lower()
    except Exception:
        return origin.lower().startswith(root.lower())


def _mount_result() -> dict:
    """轻量挂载结果（不触发任何第三方包 import）。"""
    out = dict(_STATE)
    out["program_root"] = str(program_root())
    out["policy"] = "program_dir_first_no_mixed_reload"
    return out


def mount(search: Optional[list] = None, *, force: bool = False) -> dict:
    """把程序目录依赖挂载到当前进程；幂等（不触发第三方包 import）。"""
    global _STATE
    if _STATE.get("mounted") and not force and not search:
        return _mount_result()
    cands = [Path(p) for p in search] if search else dependency_candidates()
    chosen = next((p.resolve() for p in cands if _is_dep_dir(p)), None)
    if chosen is None:
        _STATE = {
            "mounted": False, "dir": "", "candidates": [str(c) for c in cands],
            "dll_handles": [], "using_program_packages": [], "system_overrides": [],
            "missing": [], "bundled_packages": [],
        }
        return _mount_result()

    s = str(chosen)
    while s in sys.path:
        sys.path.remove(s)
    sys.path.insert(0, s)
    try:
        importlib.invalidate_caches()
    except Exception:
        pass
    handles = _register_dll_dirs(chosen)
    os.environ["AMIKA_PYDEPS_DIR"] = s
    os.environ["AMIKA_PROGRAM_DEPS"] = s

    discovered = discover_packages(chosen)
    using, overrides = [], []
    for name in discovered:
        mod = sys.modules.get(name)
        if mod is None:
            using.append(name)
            continue
        origin = _module_origin(mod)
        if _inside(origin, s):
            using.append(name)
        else:
            # 已提前从系统导入：保留现有模块，避免子模块与 C 扩展混用。
            overrides.append({"package": name, "origin": origin, "program_copy": str(chosen)})

    missing: list[str] = []
    for item in manifest_packages():
        mod_name = str(item.get("module") or item.get("name") or "").strip()
        if not mod_name:
            continue
        if mod_name not in discovered and not ((chosen / mod_name).exists()
                                              or (chosen / f"{mod_name}.py").exists()):
            missing.append(str(item.get("name") or mod_name))

    _STATE = {
        "mounted": True, "dir": s, "candidates": [str(c) for c in cands],
        "dll_handles": handles, "using_program_packages": sorted(using),
        "system_overrides": overrides, "missing": missing,
        "bundled_packages": discovered,
    }
    return _mount_result()


def status(import_probe: bool = True) -> dict:
    """返回程序依赖加载状态与清单内全部包的实际来源。"""
    out = dict(_STATE)
    mounted = bool(out.get("mounted"))
    root = str(out.get("dir") or "")
    out["program_root"] = str(program_root())
    out["manifest"] = str(_MANIFEST_FILE)
    out["required"] = {}
    for item in manifest_packages():
        name = str(item.get("module") or item.get("name") or "").strip()
        pkg = str(item.get("name") or name)
        info = {"package": pkg, "spec": str(item.get("spec") or ""),
                "available": False, "origin": "", "from_program_dir": False, "version": ""}
        try:
            mod = sys.modules.get(name)
            if mod is None and import_probe:
                mod = importlib.import_module(name)
            if mod is not None:
                origin = _module_origin(mod)
                info["origin"] = origin
                info["version"] = str(getattr(mod, "__version__", "") or "")
                info["available"] = True
                info["from_program_dir"] = bool(mounted and _inside(origin, root))
        except Exception as exc:
            info["error"] = f"{type(exc).__name__}: {exc}"
        out["required"][pkg] = info
    out["bundled_count"] = len(out.get("bundled_packages") or [])
    out["ok"] = bool(mounted and out["required"] and all(
        v.get("available") and v.get("from_program_dir") for v in out["required"].values()))
    out["policy"] = "program_dir_first_no_mixed_reload"
    return out


def format_status(info: Optional[dict] = None) -> str:
    info = info or status()
    lines = [
        "【程序目录依赖】",
        f"  程序根目录: {info.get('program_root')}",
        f"  依赖目录:   {info.get('dir') or '未找到（使用系统环境）'}",
        f"  挂载状态:   {'已挂载' if info.get('mounted') else '未挂载'}",
        f"  内置包数量: {info.get('bundled_count', len(info.get('bundled_packages') or []))}",
    ]
    for pkg, req in (info.get("required") or {}).items():
        src = "程序目录" if req.get("from_program_dir") else "非程序目录/缺失"
        extra = f" {req.get('error')}" if req.get("error") else ""
        lines.append(f"  {pkg}: {req.get('version') or '?'} ({src}) {req.get('origin') or ''}{extra}")
    overrides = info.get("system_overrides") or []
    if overrides:
        lines.append("  已保留提前导入的包: " + ", ".join(x["package"] for x in overrides))
    missing = info.get("missing") or []
    if missing:
        lines.append("  清单缺失: " + ", ".join(missing))
    return "\n".join(lines)