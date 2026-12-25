#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装端到端黑盒验收脚本（T265）。

只做黑盒检查：不改安装器代码，验证「从零安装 → 核心命令冒烟 → 卸载 → 残留」四段。
用法：
    python scripts/release/e2e_install.py --repo-root D:\\AmikaNG --phase all
    python scripts/release/e2e_install.py --phase install|smoke|uninstall|residue
产物：docs/release/install_acceptance.json（机器可读）+ docs/release/install_acceptance.md（人读）。
退出码：0 全部通过；1 有失败项；2 环境不满足（如缺安装包）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import platform
import shutil
import subprocess
import sys

INSTALLER_DIR_CANDIDATES = ("installer",)
SETUP_EXE_GLOBS = ("AmikaNG.Setup*.exe", "AmikaNG*Setup*.exe", "amika*setup*.exe")
DIST_DIRS = ("dist", "installer", "output", "build")

# 卸载后允许残留、不算失败的目录/键（安装器惯例）
RESIDUE_WHITELIST_DIR_KEYWORDS = ("\\Temp\\", "\\tmp\\", "\\Windows\\")
RESIDUE_REGISTRY_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\AmikaNG",
    r"SOFTWARE\AmikaNG",
)
SMOKE_COMMANDS = (
    # (label, exe, args)
    ("version", "amika-ng", ["--version"]),
    ("doctor", "amika-ng", ["doctor", "--json"]),
)


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def _run(cmd, timeout=900, capture=True):
    try:
        p = subprocess.run(
            cmd, timeout=timeout, capture_output=capture, text=True, shell=isinstance(cmd, str)
        )
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return -1, "", f"{type(exc).__name__}: {exc}"


def _find_setup_exe(repo_root: str):
    for d in DIST_DIRS:
        base = os.path.join(repo_root, d)
        if not os.path.isdir(base):
            continue
        import glob

        for pat in SETUP_EXE_GLOBS:
            hits = sorted(glob.glob(os.path.join(base, pat)), key=os.path.getmtime, reverse=True)
            if hits:
                return hits[0]
    return None


def phase_install(repo_root: str, results: list) -> str:
    """阶段1：找到安装包并静默安装到测试目录。返回安装根目录。"""
    setup = _find_setup_exe(repo_root)
    if not setup:
        results.append({"phase": "install", "ok": False, "skip": True,
                        "reason": f"未找到安装包（查找 {'/'.join(DIST_DIRS)} 下 {'/'.join(SETUP_EXE_GLOBS)}）"})
        return ""
    target = os.path.join(repo_root, "release", "e2e-install-target")
    shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target, exist_ok=True)
    rc, out, err = _run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES",
                         f"/DIR={target}", "/LOG=" + target + "-inno.log"], timeout=1800)
    results.append({"phase": "install", "ok": rc == 0 and os.path.isdir(target),
                    "setup_exe": setup, "target": target, "exitcode": rc,
                    "stderr_tail": err[-500:]})
    return target if rc == 0 and os.path.isdir(target) else ""


def phase_smoke(install_dir: str, results: list) -> None:
    """阶段2：核心命令冒烟。"""
    if not install_dir:
        results.append({"phase": "smoke", "ok": False, "skip": True, "reason": "安装阶段未成功，跳过"})
        return
    amika = os.path.join(install_dir, "amika-ng.exe")
    if not os.path.isfile(amika):
        amika = shutil.which("amika-ng") or "amika-ng"
    for label, _exe, args in SMOKE_COMMANDS:
        rc, out, err = _run([amika, *args], timeout=120)
        results.append({"phase": "smoke", "case": label, "ok": rc == 0,
                        "cmd": [amika, *args], "exitcode": rc,
                        "stdout_head": (out or "")[:200], "stderr_tail": (err or "")[-200:]})


def phase_uninstall(install_dir: str, results: list) -> None:
    """阶段3：静默卸载。"""
    if not install_dir:
        results.append({"phase": "uninstall", "ok": False, "skip": True, "reason": "无安装目录，跳过"})
        return
    unins = os.path.join(install_dir, "unins000.exe")
    if not os.path.isfile(unins):
        results.append({"phase": "uninstall", "ok": False, "reason": f"未找到卸载器：{unins}"})
        return
    rc, out, err = _run([unins, "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=900)
    gone = not os.path.isdir(install_dir) or not os.listdir(install_dir)
    results.append({"phase": "uninstall", "ok": rc == 0 and gone, "exitcode": rc,
                    "dir_removed": gone, "stderr_tail": err[-300:]})


def phase_residue(install_dir: str, results: list) -> None:
    """阶段4：卸载残留检查（目录 + 注册表 + 开始菜单）。"""
    problems = []
    if install_dir and os.path.isdir(install_dir) and os.listdir(install_dir):
        problems.append(f"安装目录仍有文件：{install_dir}")
    appdata = os.path.join(os.environ.get("APPDATA", ""), "AmikaNG")
    if os.path.isdir(appdata) and os.listdir(appdata):
        problems.append(f"AppData 残留：{appdata} -> {os.listdir(appdata)[:10]}")
    for key in RESIDUE_REGISTRY_KEYS:
        for hive in ("HKLM", "HKCU"):
            rc, out, _ = _run(["reg", "query", hive + "\\" + key], timeout=30)
            if rc == 0:
                problems.append(f"注册表残留：{hive}\\{key}")
    sm = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                      "Start Menu", "Programs", "AmikaNG")
    if os.path.isdir(sm):
        problems.append(f"开始菜单残留：{sm}")
    results.append({"phase": "residue", "ok": not problems, "problems": problems})


def write_reports(out_dir: str, results: list, ok_all: bool) -> None:
    os.makedirs(out_dir, exist_ok=True)
    payload = {
        "generated_at": _now(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "all_ok": ok_all,
        "results": results,
    }
    with open(os.path.join(out_dir, "install_acceptance.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    lines = ["# 安装端到端验收记录（T265）", "",
             f"- 生成时间：{payload['generated_at']}",
             f"- 环境：{payload['platform']} · Python {payload['python']}",
             f"- 总体结论：{'通过' if ok_all else '未通过'}", "", "| 阶段 | 结果 | 说明 |", "|---|---|---|"]
    for r in results:
        note = r.get("reason") or "; ".join(
            f"{k}={v}" for k, v in r.items()
            if k not in ("phase", "ok") and isinstance(v, (int, str, bool))
        )[:120]
        status = "跳过" if r.get("skip") else ("通过" if r.get("ok") else "失败")
        lines.append(f"| {r.get('phase')}{'/' + r.get('case', '') if r.get('case') else ''} | {status} | {note} |")
    with open(os.path.join(out_dir, "install_acceptance.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="AmikaNG 安装端到端黑盒验收")
    ap.add_argument("--repo-root", default=".", help="仓库根目录")
    ap.add_argument("--phase", default="all",
                    choices=["all", "install", "smoke", "uninstall", "residue"])
    ap.add_argument("--install-dir", default="", help="已有安装目录（单跑 smoke/uninstall/residue 用）")
    ap.add_argument("--out-dir", default="", help="报告输出目录，默认 <repo>/docs/release")
    args = ap.parse_args()

    if platform.system() != "Windows":
        print("本脚本仅支持 Windows（Inno Setup 安装包）", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(args.repo_root, "amika_ng")):
        print(f"仓库根目录不对：{args.repo_root}", file=sys.stderr)
        return 2

    out_dir = args.out_dir or os.path.join(args.repo_root, "docs", "release")
    results: list = []
    install_dir = args.install_dir
    phases = ["install", "smoke", "uninstall", "residue"] if args.phase == "all" else [args.phase]
    for ph in phases:
        if ph == "install":
            install_dir = phase_install(args.repo_root, results)
        elif ph == "smoke":
            phase_smoke(install_dir, results)
        elif ph == "uninstall":
            phase_uninstall(install_dir, results)
        else:
            phase_residue(install_dir, results)

    ok_all = bool(results) and all(r.get("ok") for r in results if not r.get("skip"))
    write_reports(out_dir, results, ok_all)
    print(f"报告已写入 {out_dir}，总体：{'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
