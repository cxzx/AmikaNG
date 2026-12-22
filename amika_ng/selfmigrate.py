# -*- coding: utf-8 -*-
"""0.33.0 自我搬家（参考 NectarLink 的本地优先配对思路）.

把 AmikaNG 自身、用户资料目录和已安装软件清单打包成一个可校验的迁移包；
在新电脑上恢复文件、校验 SHA-256，并生成 winget 软件安装计划。
纯标准库；不会上传任何数据，也不会在未确认时静默安装软件。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "amika.migrate/1"
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", "__MACOSX"}
DEFAULT_PROJECT = Path(__file__).resolve().parents[1]


def _sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def host_profile() -> dict[str, Any]:
    return {"hostname": platform.node(), "system": platform.system(),
            "release": platform.release(), "machine": platform.machine(),
            "python": platform.python_version(), "time": int(time.time())}


def installed_software() -> list[dict[str, str]]:
    """读取 Windows 已安装软件（注册表 Uninstall 三个视图），其他系统返回空。"""
    out: list[dict[str, str]] = []
    if os.name != "nt":
        return out
    try:
        from . import selfwin
        winreg = selfwin.winreg()
        if winreg is None:
            return out
    except Exception:
        return out
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    seen = set()
    for hive, sub in roots:
        try:
            key = winreg.OpenKey(hive, sub)
        except OSError:
            continue
        with key:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(key, name) as k:
                        def val(n):
                            try:
                                return str(winreg.QueryValueEx(k, n)[0] or "").strip()
                            except OSError:
                                return ""
                        dn = val("DisplayName")
                        if not dn or dn.lower() in seen:
                            continue
                        seen.add(dn.lower())
                        out.append({"name": dn, "version": val("DisplayVersion"),
                                    "publisher": val("Publisher"),
                                    "winget": guess_winget_id(dn, val("Publisher"))})
                except OSError:
                    continue
    return sorted(out, key=lambda x: x["name"].lower())


def guess_winget_id(name: str, publisher: str = "") -> str:
    """保守生成 winget 搜索提示；无法确定时给搜索词而不是伪造 ID。"""
    clean = " ".join((name or "").replace("(x64)", "").replace("(x86)", "").split())
    if not clean:
        return ""
    return f"search:{clean}"


def scan_paths(paths: Iterable[str | Path], *, max_file_mb: int = 512,
               max_files: int = 200000) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in paths:
        p = Path(raw).expanduser().resolve()
        if not p.exists():
            continue
        root = p.parent if p.is_file() else p
        walk = [p] if p.is_file() else [p]
        for base in walk:
            if base.is_file():
                st = base.stat()
                if st.st_size <= max_file_mb * 1024 * 1024:
                    items.append({"source": str(base), "root": str(base.parent),
                                  "rel": base.name, "size": st.st_size})
                continue
            for dp, dns, fns in os.walk(base):
                dns[:] = [d for d in dns if d not in SKIP_DIRS]
                for fn in fns:
                    f = Path(dp) / fn
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    if st.st_size > max_file_mb * 1024 * 1024:
                        continue
                    items.append({"source": str(f), "root": str(base),
                                  "rel": f.relative_to(base).as_posix(), "size": st.st_size})
                    if len(items) >= max_files:
                        return items
    return items


def build_manifest(source_root: str | Path | None = None, *, include_dirs: Iterable[str] = (),
                   include_files: Iterable[str] = (), include_software: bool = True,
                   max_file_mb: int = 512) -> dict[str, Any]:
    root = Path(source_root).resolve() if source_root else DEFAULT_PROJECT
    # 默认只带 AmikaNG 自身源码与数据，不扫整个磁盘/浏览器隐私目录
    sources = [root] + [Path(x).expanduser().resolve() for x in include_dirs] + \
              [Path(x).expanduser().resolve() for x in include_files]
    entries = scan_paths(sources, max_file_mb=max_file_mb)
    # 多根目录冲突时用 root 名 + 序号消歧
    manifest_files = []
    counters: dict[str, int] = {}
    for e in entries:
        r = Path(e["root"])
        if r == root:
            prefix = "app"
        else:
            base = r.name or "data"
            n = counters.get(base, 0)
            counters[base] = n + 1
            prefix = f"data/{base}_{n}" if n else f"data/{base}"
        manifest_files.append({"source": e["source"], "arcname": f"files/{prefix}/{e['rel']}",
                               "root": e["root"], "rel": e["rel"], "size": e["size"]})
    return {"schema": SCHEMA, "created": int(time.time()), "source_root": str(root),
            "host": host_profile(), "files": manifest_files,
            "software": installed_software() if include_software else [], "total_bytes": sum(e["size"] for e in manifest_files)}


def create_bundle(out_zip: str | Path, *, source_root: str | Path | None = None,
                  include_dirs: Iterable[str] = (), include_files: Iterable[str] = (),
                  include_software: bool = True, max_file_mb: int = 512,
                  progress=None) -> dict[str, Any]:
    out = Path(out_zip).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    mf = build_manifest(source_root, include_dirs=include_dirs, include_files=include_files,
                        include_software=include_software, max_file_mb=max_file_mb)
    if progress:
        progress(0, len(mf["files"]))
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as z:
        for i, e in enumerate(mf["files"]):
            src = Path(e["source"])
            if not src.is_file():
                continue
            try:
                e["sha256"] = _sha256_file(src)
            except OSError:
                e.pop("source", None)
                continue
            z.write(src, e["arcname"])
            if progress and (i % 50 == 0):
                progress(i + 1, len(mf["files"]))
        # 不把本机绝对路径写进可搬移的清单
        safe_mf = dict(mf)
        safe_mf["files"] = [{k: v for k, v in e.items() if k != "source"} for e in mf["files"]]
        z.writestr("migration.json", json.dumps(safe_mf, ensure_ascii=False, indent=1))
    return {"ok": True, "bundle": str(out), "bytes": out.stat().st_size, "files": len(mf["files"]),
            "software": len(mf["software"]), "sha256": _sha256_file(out), "manifest": mf}


def read_manifest(bundle: str | Path) -> dict[str, Any]:
    with zipfile.ZipFile(bundle) as z:
        return json.loads(z.read("migration.json").decode("utf-8"))


def _safe_member(name: str) -> bool:
    return not (name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts or ":" in name)


def restore(bundle: str | Path, target_root: str | Path, *, overwrite: bool = False,
            only_app: bool = False) -> dict[str, Any]:
    target = Path(target_root).resolve()
    target.mkdir(parents=True, exist_ok=True)
    restored, skipped, failed = 0, 0, []
    with zipfile.ZipFile(bundle) as z:
        mf = json.loads(z.read("migration.json").decode("utf-8"))
        by_arc = {e["arcname"]: e for e in mf.get("files", [])}
        for e in mf.get("files", []):
            arc = e["arcname"]
            if only_app and not arc.startswith("files/app/"):
                skipped += 1
                continue
            if not arc.startswith("files/") or not _safe_member(arc):
                continue
            dest = target / arc[len("files/"):]
            if dest.exists() and not overwrite:
                skipped += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(arc) as src, dest.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            want = e.get("sha256")
            if want and _sha256_file(dest) != want:
                failed.append(arc)
                try:
                    dest.unlink()
                except OSError:
                    pass
                continue
            st = dest.stat()
            os.utime(dest, (st.st_atime, st.st_mtime))
            restored += 1
    report = {"ok": not failed, "target": str(target), "restored": restored, "skipped": skipped,
              "failed": failed, "software": mf.get("software", []),
              "install_plan": software_plan(mf.get("software", []))}
    (target / "migration_restore_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def software_plan(software: list[dict[str, str]]) -> list[dict[str, str]]:
    plan = []
    for s in software or []:
        name = str(s.get("name") or "").strip()
        if not name:
            continue
        hint = str(s.get("winget") or guess_winget_id(name))
        cmd = f'winget install --exact --name "{name}" --accept-package-agreements --accept-source-agreements'
        plan.append({"name": name, "version": s.get("version", ""), "hint": hint, "command": cmd})
    return plan


def install_software(list_or_manifest: str | Path | dict | list, *, execute: bool = False,
                     limit: int = 0) -> dict[str, Any]:
    """仅生成安装计划；execute=True 才逐个调用 winget（仍可能失败，逐条报告）。"""
    if isinstance(list_or_manifest, (str, Path)):
        p = Path(list_or_manifest)
        data = json.loads(p.read_text(encoding="utf-8")) if p.suffix.lower() == ".json" else read_manifest(p)
        sw = data.get("software", []) if isinstance(data, dict) else data
    elif isinstance(list_or_manifest, dict):
        sw = list_or_manifest.get("software", [])
    else:
        sw = list_or_manifest
    plan = software_plan(sw)
    if limit:
        plan = plan[:limit]
    if not execute:
        return {"ok": True, "executed": False, "count": len(plan), "plan": plan,
                "note": "确认后在 Windows 上以 execute=True 执行 winget"}
    results = []
    for item in plan:
        try:
            r = subprocess.run(["winget", "install", "--exact", "--name", item["name"],
                                "--accept-package-agreements", "--accept-source-agreements"],
                               capture_output=True, text=True, timeout=900)
            results.append({"name": item["name"], "code": r.returncode, "ok": r.returncode == 0})
        except Exception as exc:
            results.append({"name": item["name"], "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"ok": all(x.get("ok") for x in results), "executed": True, "results": results}


def self_pack(package_dir: str | Path, target_dir: str | Path) -> dict[str, Any]:
    """仅迁移 AmikaNG 自身（跨盘/换目录后可直接运行）。"""
    dst = Path(target_dir).resolve()
    src = Path(package_dir).resolve()
    if dst == src:
        return {"ok": True, "target": str(dst), "copied": 0, "same": True}
    copied = 0
    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if d not in SKIP_DIRS and d != "dist"]
        rel = Path(dp).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for fn in fns:
            s = Path(dp) / fn
            d = dst / rel / fn
            if s.is_file() and (not d.exists() or d.stat().st_mtime < s.stat().st_mtime):
                shutil.copy2(s, d)
                copied += 1
    return {"ok": True, "target": str(dst), "copied": copied, "same": False}