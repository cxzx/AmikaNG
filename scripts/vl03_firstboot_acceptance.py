#!/usr/bin/env python3
"""VL-03 首启五条验收（AutoDriveOS/VillaOS v3）。

验收五条（口径来自任务 T193/VL-03）：
  A1 uname -r == 7.0.14-30-pve
  A2 vmbr0 有 IPv4 地址
  A3 pve-cluster / pveproxy / pvestatd 三个服务均为 active
  A4 /var/lib/villa/steps/*.done 至少存在 base.done
  A5 curl -k https://127.0.0.1:8006 返回 200

用法：
  python scripts/vl03_firstboot_acceptance.py --host root@<PVE宿主机IP> [--json]

纯标准库；每条结论附真实命令输出作为证据，退出码 0=全部通过。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field

EXPECTED_KERNEL = "7.0.14-30-pve"
PVE_SERVICES = ("pve-cluster", "pveproxy", "pvestatd")
STEPS_DIR = "/var/lib/villa/steps"
PVEPROXY_URL = "https://127.0.0.1:8006"


@dataclass
class CheckResult:
    check_id: str
    name: str
    passed: bool
    evidence: str
    commands: list = field(default_factory=list)


def run_remote(host: str, cmd: str, timeout: int = 60) -> str:
    """在宿主机上执行命令，返回 stdout+stderr（证据原文）。"""
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd],
        capture_output=True, text=True, timeout=timeout,
    )
    return (proc.stdout or "") + (proc.stderr or "")


def check_a1_kernel(host: str) -> CheckResult:
    out = run_remote(host, "uname -r").strip()
    return CheckResult("A1", "内核版本", out == EXPECTED_KERNEL,
                       f"uname -r -> {out!r}, expected {EXPECTED_KERNEL!r}",
                       ["uname -r"])


def check_a2_vmbr0(host: str) -> CheckResult:
    out = run_remote(host, "ip -4 addr show vmbr0")
    has_ip = "inet " in out
    return CheckResult("A2", "vmbr0 有 IPv4", has_ip, out.strip(), ["ip -4 addr show vmbr0"])


def check_a3_services(host: str) -> CheckResult:
    cmd = "for s in " + " ".join(PVE_SERVICES) + "; do echo -n \"$s=\"; systemctl is-active $s; done"
    out = run_remote(host, cmd)
    passed = all(f"{s}=active" in out for s in PVE_SERVICES)
    return CheckResult("A3", "PVE 三服务 active", passed, out.strip(), [cmd])


def check_a4_steps(host: str) -> CheckResult:
    cmd = f"ls {STEPS_DIR}/ 2>&1; test -f {STEPS_DIR}/base.done && echo BASE_DONE=yes || echo BASE_DONE=no"
    out = run_remote(host, cmd)
    passed = "BASE_DONE=yes" in out
    return CheckResult("A4", "steps 标记至少 base.done", passed, out.strip(), [cmd])


def check_a5_pveproxy(host: str) -> CheckResult:
    cmd = ("curl -ksS -o /dev/null -w '%{http_code}' "
           f"--max-time 15 {PVEPROXY_URL}")
    out = run_remote(host, cmd).strip()
    passed = out == "200"
    return CheckResult("A5", "pveproxy 8006 返回 200", passed,
                       f"curl -w http_code -> {out!r}", [cmd])


CHECKS = (check_a1_kernel, check_a2_vmbr0, check_a3_services,
          check_a4_steps, check_a5_pveproxy)


def run_all(host: str) -> list:
    return [fn(host) for fn in CHECKS]


def main() -> int:
    ap = argparse.ArgumentParser(description="VL-03 first-boot acceptance")
    ap.add_argument("--host", required=True, help="ssh 目标，如 root@10.0.0.5")
    ap.add_argument("--json", action="store_true", help="输出 JSON 便于归档")
    args = ap.parse_args()

    results = run_all(args.host)
    if args.json:
        print(json.dumps([r.__dict__ for r in results], ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"[{'PASS' if r.passed else 'FAIL'}] {r.check_id} {r.name}")
            print(f"  证据: {r.evidence}")
        failed = [r.check_id for r in results if not r.passed]
        print(f"总计 {len(results)} 条，通过 {len(results) - len(failed)}，失败: {failed or '无'}")

    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
