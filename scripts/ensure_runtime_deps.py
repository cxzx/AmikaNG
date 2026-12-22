#!/usr/bin/env python3
"""把运行时依赖包统一收编到程序目录 runtime/pydeps（不安装到宿主机）。

用途：
- 安装程序构建前调用：确保清单内全部 Python 包都在 ``runtime/pydeps``，随后一起打进 runtime.zip；
- 仅使用 ``pip install --target <程序目录>/runtime/pydeps``，绝不写入系统 site-packages；
- 安装后在隔离子进程（-I -S）中逐包校验：模块必须真实来自 runtime/pydeps。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "amika_ng" / "runtime_manifest.json"
DEFAULT_TARGET = ROOT / "runtime" / "pydeps"

_PROBE = r'''
import importlib, json, os, sys
target = os.path.realpath(sys.argv[1])
sys.path.insert(0, target)
modules = json.loads(sys.argv[2])
out = {}
for name in modules:
    try:
        mod = importlib.import_module(name)
        origin = getattr(mod, "__file__", None) or ""
        if not origin:
            for entry in list(getattr(mod, "__path__", []) or []):
                if entry:
                    origin = entry
                    break
        ok = False
        if origin:
            o = os.path.realpath(origin)
            try:
                ok = os.path.commonpath([o, target]) == target
            except Exception:
                ok = o.lower().startswith(target.lower())
        out[name] = {"ok": bool(ok), "origin": origin,
                     "version": str(getattr(mod, "__version__", "") or "")}
    except Exception as exc:
        out[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
print("__RESULT__" + json.dumps(out, ensure_ascii=False))
'''


def platform_key() -> str:
    return "win32" if sys.platform == "win32" else "non-win32"


def load_manifest(path: Path = MANIFEST) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("packages"), list):
        raise ValueError(f"运行时依赖清单格式无效: {path}")
    return data


def manifest_packages(platform: str | None = None) -> list[dict]:
    key = platform or platform_key()
    out = []
    for item in load_manifest().get("packages", []):
        plat = str(item.get("platform") or "all").lower()
        if plat in ("all", key):
            out.append(dict(item))
    return out


def check_imports(target: Path, modules: list[str] | None = None) -> dict:
    """在隔离子进程中检查每个模块是否确实来自 target 目录。"""
    target = target.resolve()
    if modules is None:
        modules = [str(p.get("module") or p.get("name")) for p in manifest_packages()]
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-c", _PROBE, str(target), json.dumps(modules)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("__RESULT__"):
            return json.loads(line[len("__RESULT__"):])
    detail = (proc.stderr or proc.stdout or "").strip()[-1000:]
    raise RuntimeError(f"依赖隔离校验子进程失败（exit={proc.returncode}）：{detail}")


def _ensure_inside_program_dir(target: Path) -> Path:
    target = target.resolve()
    root = ROOT.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise SystemExit(f"拒绝安装：目标必须在程序目录内（{root}），实际为 {target}") from exc
    return target


def ensure_runtime_deps(target: Path = DEFAULT_TARGET, *, index_url: str = "",
                        check_only: bool = False, log=print) -> dict:
    target = _ensure_inside_program_dir(Path(target))
    target.mkdir(parents=True, exist_ok=True)
    packages = manifest_packages()
    modules = [str(p.get("module") or p.get("name")) for p in packages]
    before = check_imports(target, modules)
    missing = []
    for pkg in packages:
        mod = str(pkg.get("module") or pkg.get("name"))
        if not before.get(mod, {}).get("ok"):
            missing.append(pkg)
    if not missing:
        log(f"runtime deps ready: {len(packages)}/{len(packages)} from {target}")
        return {"ok": True, "target": str(target), "installed": [], "verified": before}

    specs = [str(p.get("spec") or p.get("name")) for p in missing]
    log(f"程序目录缺少 {len(specs)} 个依赖：{', '.join(specs)}")
    if check_only:
        return {"ok": False, "target": str(target), "missing": specs, "verified": before}

    log(f"只安装到程序私有目录（--target）：{target}")
    cmd = [
        sys.executable, "-m", "pip", "install",
        "--disable-pip-version-check", "--no-input", "--no-cache-dir",
        "--target", str(target), "--upgrade", "--upgrade-strategy", "only-if-needed",
    ]
    if index_url:
        cmd += ["--index-url", index_url]
    cmd += specs
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.stdout:
        tail = "\n".join(proc.stdout.strip().splitlines()[-6:])
        log(tail)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[-2000:]
        raise RuntimeError(f"pip 安装到程序目录失败（exit={proc.returncode}）：{err}")

    for d in target.glob("**/__pycache__"):
        shutil.rmtree(d, ignore_errors=True)
    after = check_imports(target, modules)
    bad = {k: v for k, v in after.items() if not v.get("ok")}
    if bad:
        raise RuntimeError("依赖仍在程序目录外或无法导入：" + json.dumps(bad, ensure_ascii=False))
    log(f"runtime deps ready: {len(packages)}/{len(packages)} from {target}")
    return {
        "ok": True, "target": str(target), "installed": specs,
        "verified": after,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把全部运行时依赖收编到程序目录 runtime/pydeps")
    parser.add_argument("--target", default=str(DEFAULT_TARGET), help="程序目录内的目标目录")
    parser.add_argument("--index-url", default="", help="可选 pip 镜像")
    parser.add_argument("--check-only", action="store_true", help="只检查，不安装")
    args = parser.parse_args(argv)
    try:
        res = ensure_runtime_deps(Path(args.target), index_url=args.index_url,
                                  check_only=args.check_only)
    except Exception as exc:
        print(f"ensure_runtime_deps failed: {exc}", file=sys.stderr)
        return 1
    if not res.get("ok"):
        print("missing: " + ", ".join(res.get("missing") or []), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())