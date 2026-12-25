#!/usr/bin/env python3
"""VillaOS <-> AmikaNG 桥接工具（v1，2026-12-26）。

用途：
  - 校验 AmikaNG 环境可用（尝试复用 amika_ng.cli 的 doctor 逻辑，失败则降级为目录检查）；
  - 定位 os/VillaOS 与 os/AutoDriveOS 目录并输出状态摘要；
  - 为后续把 amika 步骤接入 VillaOS 构建流程（step_amika）提供入口。

用法：
  python scripts/villa_amika_bridge.py [--root PATH] [--json]

注意（待核实）：
  - 未读 amika_ng/cli.py 的 doctor 实现细节，import 失败时降级为仅做目录检查；
  - VillaOS bootstrap 的接入点未确认，本脚本暂不修改任何构建文件。
"""

import argparse
import json
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TARGETS = {
    "villa": os.path.join("os", "VillaOS"),
    "autodrive": os.path.join("os", "AutoDriveOS"),
}


def check_amika_env() -> dict:
    """尝试用 amika_ng 自身做环境自检；import 失败则降级。"""
    result = {"mode": "doctor", "ok": False, "detail": ""}
    try:
        from amika_ng import cli  # noqa: F401
        # 待核实：cli 中 doctor 子命令的真实入口名，此处按保守方式探测。
        if hasattr(cli, "doctor"):
            cli.doctor()
            result["ok"] = True
        else:
            result["mode"] = "import-only"
            result["ok"] = True
            result["detail"] = "amika_ng.cli 可导入，但未找到 doctor 入口（待核实），跳过深度自检"
    except Exception as exc:  # 降级：不做环境检查，只记录原因
        result["mode"] = "fallback"
        result["detail"] = f"amika_ng 导入失败（{exc.__class__.__name__}: {exc}），降级为目录检查"
    return result


def check_targets() -> dict:
    out = {}
    for name, rel in TARGETS.items():
        path = os.path.join(REPO_ROOT, rel)
        out[name] = {
            "path": path,
            "exists": os.path.isdir(path),
            "has_src": os.path.isdir(os.path.join(path, "src")),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="VillaOS <-> AmikaNG bridge (v1)")
    parser.add_argument("--root", default=REPO_ROOT, help="仓库根目录（默认脚本上级目录）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    report = {
        "root": args.root,
        "amika_env": check_amika_env(),
        "targets": check_targets(),
        "next_step": "step_amika 接入 VillaOS bootstrap（待核实接入点后实施）",
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        env = report["amika_env"]
        print(f"amika env : [{env['mode']}] {'OK' if env['ok'] else 'FAIL'} {env['detail']}")
        for name, info in report["targets"].items():
            status = "OK" if info["exists"] else "MISSING"
            print(f"{name:<10}: [{status}] {info['path']}")

    ok = report["amika_env"]["ok"] and all(t["exists"] for t in report["targets"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
