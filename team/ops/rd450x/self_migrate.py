"""把团队从这台 Windows 笔记本自助搬到 PVE 上的 LXC 容器里。

设计原则：
1. 默认 dry-run，只打印将要执行的命令；--go 才真跑。
2. 每一步都可单独重跑（幂等）：容器已存在就跳过、服务已存在就重装。
3. 失败即停，不产生"半迁移"状态；迁移前先在 PVE 上打快照。
4. 全程写 journal（event=migrate_*），事后可核。

用法（在 team/ 目录下）：
    python self_migrate.py --host 100.x.y.z --user root --key C:\\path\\id_ed25519          # 看计划
    python self_migrate.py --host 100.x.y.z --user root --key ... --go                    # 真跑
    python self_migrate.py --host ... --go --step container                               # 只建容器

前置（必须人工完成，脚本不碰）：
    - PVE 宿主机能从这台笔记本 SSH 登录（Tailscale 或内网）
    - PVE 上已下载 LXC 模板 ubuntu-24.04-standard
    - 浏览器登录态（DeepSeek / Copilot）不在这里处理，见 PVE.md 第六节
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parents[2]          # .../AmikaTest/team
JOURNAL = TEAM / "logs" / "journal.jsonl"
CTID = "201"
CT_HOST = "amika-team"
TMPL = "local:vztmpl/ubuntu-24.04-standard_24.04-2_amd64.tar.zst"
REMOTE_DIR = "/home/terry/AmikaTest/team"

# 只搬运行必需；历史产出、浏览器档案、node_modules 一律不搬
EXCLUDES = ["logs", "data/papers", "skills/*/node_modules",
            "runtime/amika_cp/data/deepseek-profile", "__pycache__", ".venv"]


def log(event: str, **kw) -> None:
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "event": event, **kw}, ensure_ascii=False)
    with JOURNAL.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


class Migrator:
    def __init__(self, host: str, user: str, key: str = "", go: bool = False):
        self.target = f"{user}@{host}"
        self.key = key
        self.go = go
        self.ssh_base = ["ssh", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10"]
        if key:
            self.ssh_base += ["-i", key]

    # --- 底层 -----------------------------------------------------------------
    def run(self, cmd: list[str], input_bytes: bytes | None = None) -> tuple[int, str]:
        printable = " ".join(cmd)
        if not self.go:
            print(f"  [dry-run] {printable[:160]}")
            return 0, ""
        p = subprocess.run(cmd, input=input_bytes, capture_output=True)
        out = (p.stdout + p.stderr).decode("utf-8", "replace").strip()
        if out:
            print("    " + out.replace("\n", "\n    ")[:1200])
        return p.returncode, out

    def ssh(self, remote: str) -> tuple[int, str]:
        return self.run(self.ssh_base + [self.target, remote])

    def scp_tar(self, remote_path: str) -> tuple[int, str]:
        """Windows 自带 bsdtar：本地打包 → 走 ssh 的 stdin 落到远端指定文件。
        不依赖 rsync（Windows 上没有），也不依赖远端有 tar 之外的工具。"""
        if not self.go:
            print(f"  [dry-run] tar czf - (team, 排除 {len(EXCLUDES)} 类) | ssh {self.target} 'cat > {remote_path}'")
            return 0, ""
        import io
        import tarfile
        buf = io.BytesIO()

        def _skip(ti: tarfile.TarInfo):
            rel = ti.name.replace("\\", "/")
            if any(x in rel for x in ("__pycache__", "/.venv/", "node_modules", "deepseek-profile")):
                return None
            if rel.startswith("team/logs/") or rel.startswith("team/data/papers/"):
                return None
            return ti

        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            tf.add(TEAM, arcname="team", filter=_skip)
        print(f"    打包完成 {len(buf.getvalue()) / 1e6:.1f} MB，发送中…")
        cmd = self.ssh_base + [self.target, f"cat > {remote_path}"]
        p = subprocess.run(cmd, input=buf.getvalue(), capture_output=True)
        out = (p.stdout + p.stderr).decode("utf-8", "replace").strip()
        if out:
            print("    " + out[:600])
        return p.returncode, out

    # --- 步骤 -----------------------------------------------------------------
    def preflight(self) -> bool:
        print("① 预检：SSH / 模板 / 磁盘")
        rc, out = self.ssh("pveversion | head -1; pct list | head -5; "
                           f"ls /var/lib/vz/template/cache/ | grep -i ubuntu || true; df -h /var/lib/vz | tail -1")
        ok = rc == 0 or not self.go
        log("migrate_preflight", ok=ok, host=self.target)
        return ok

    def snapshot(self) -> None:
        print("② 迁移前快照（有则跳过）")
        self.ssh(f"pct snapshot {CTID} pre-migrate-$(date +%m%d%H%M) 2>/dev/null || echo 'no such ct yet, skip'")

    def container(self) -> bool:
        print("③ 建 LXC 容器（已存在则跳过）")
        rc, _ = self.ssh(f"pct status {CTID} >/dev/null 2>&1 && echo exists || echo missing")
        create = (f"pct create {CTID} {TMPL} --hostname {CT_HOST} --cores 2 --memory 4096 "
                  f"--swap 1024 --rootfs local-lvm:32 --unprivileged 1 --features nesting=1 "
                  f"--net0 name=eth0,bridge=vmbr0,ip=dhcp --onboot 1 && pct start {CTID}")
        rc2, out = self.ssh(f"if pct status {CTID} >/dev/null 2>&1; then echo 'already exists'; else {create}; fi")
        ok = rc2 == 0 or not self.go
        log("migrate_container", ctid=CTID, ok=ok)
        return ok

    def payload(self) -> bool:
        print("④ 铺代码（不搬历史产出）")
        rc, out = self.ssh(f"pct exec {CTID} -- bash -lc 'id terry >/dev/null 2>&1 || "
                           f"(useradd -m terry && usermod -aG sudo terry); mkdir -p {REMOTE_DIR}; true'")
        if self.go and rc != 0:
            return False
        rc2, _ = self.scp_tar("/tmp/team.tar.gz")   # 笔记本 → 宿主 /tmp
        if self.go and rc2 != 0:
            return False
        # 宿主 /tmp → 容器内解包
        rc3, _ = self.ssh(f"pct push {CTID} /tmp/team.tar.gz /tmp/team.tar.gz && "
                          f"pct exec {CTID} -- bash -lc 'mkdir -p /home/terry/AmikaTest && "
                          f"tar xzf /tmp/team.tar.gz -C /home/terry/AmikaTest --strip-components=1 && "
                          f"chown -R terry:terry /home/terry/AmikaTest'")
        ok = rc3 == 0 or not self.go
        log("migrate_payload", ok=ok, dir=REMOTE_DIR)
        return ok

    def env(self) -> bool:
        print("⑤ 建 venv 装依赖")
        rc, out = self.ssh(
            f"pct exec {CTID} -- bash -lc 'apt-get update -qq && apt-get install -y -qq python3-venv git rsync >/dev/null && "
            f"cd {REMOTE_DIR} && python3 -m venv .venv && .venv/bin/pip -q install -r requirements.txt'")
        ok = rc == 0 or not self.go
        log("migrate_env", ok=ok)
        return ok

    def services(self) -> bool:
        print("⑥ 装 systemd 单元（替代 Windows 的 VBS 拉起）")
        py = f"{REMOTE_DIR}/.venv/bin/python"
        units = {
            "amika-forever": f"{py} {REMOTE_DIR}/forever.py --interval 120 --batch 2 --min-pending 2",
            "amika-channel-watch": f"{py} {REMOTE_DIR}/channel_health.py watch --interval 180",
            "amika-proactive": f"{py} {REMOTE_DIR}/proactive.py watch --interval 1800",
            "amika-wallet": f"{py} {REMOTE_DIR}/mcy_wallet.py watch --interval 1800",
        }
        for name, cmd in units.items():
            unit = (f"[Unit]\nDescription={name}\nAfter=network-online.target\n"
                    f"[Service]\nUser=terry\nWorkingDirectory={REMOTE_DIR}\n"
                    f"ExecStart={cmd}\nRestart=always\nRestartSec=30\n"
                    f"[Install]\nWantedBy=multi-user.target\n")
            b64 = __import__("base64").b64encode(unit.encode()).decode()
            self.ssh(f"pct exec {CTID} -- bash -lc 'echo {b64} | base64 -d > /etc/systemd/system/{name}.service "
                     f"&& systemctl daemon-reload && systemctl enable --now {name}'")
        log("migrate_services", units=list(units))
        return True

    def verify(self) -> bool:
        print("⑦ 自检（只读，不派活）")
        rc, out = self.ssh(f"pct exec {CTID} -- bash -lc 'cd {REMOTE_DIR} && .venv/bin/python proactive.py status | head -20'")
        ok = rc == 0 or not self.go
        log("migrate_verify", ok=ok)
        return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True, help="PVE 宿主机地址（Tailscale 100.x 或内网 IP）")
    ap.add_argument("--user", default="root")
    ap.add_argument("--key", default="", help="私钥路径（Windows 路径）")
    ap.add_argument("--go", action="store_true", help="不加就是 dry-run")
    ap.add_argument("--step", default="all",
                    choices=["all", "preflight", "container", "payload", "env", "services", "verify"])
    a = ap.parse_args()

    m = Migrator(a.host, a.user, a.key, go=a.go)
    print(f"目标 {m.target} | 模式 {'实际执行' if a.go else 'dry-run（加 --go 才真跑）'}\n")
    plan = [("preflight", m.preflight), ("snapshot", m.snapshot), ("container", m.container),
            ("payload", m.payload), ("env", m.env), ("services", m.services), ("verify", m.verify)]
    for name, fn in plan:
        if a.step != "all" and name != a.step:
            continue
        if fn() is False:
            print(f"\n✗ 卡在 {name}，已停。迁移前有快照，故障可在 PVE 上 pct rollback 回滚。")
            log("migrate_abort", step=name)
            return 1
    print("\n✓ 走完。下一步：观察 3 天，再决定是否把 orchestrator 切到这上面跑。")
    log("migrate_done", step=a.step)
    return 0


if __name__ == "__main__":
    sys.exit(main())