"""宿主机安全防御、检查、攻击防护与隔离取证（0.24.0）。

定位：**主动自保防御（active self-defense）**——发现攻击 → 告警 → 自动/确认后封禁、断连、隔离、取证。
`counterattack` 仅限本机范围内的反制自保，不包含任何对外扫描、入侵或攻击其他主机；
`outbound_attack` 永远为 False。

能力：
* 宿主机姿态采集（Linux / Windows）：root 账号、SSH 配置、监听端口、防火墙、可疑 cron、
  可疑进程、登录失败爆破、SELinux/AppArmor、Windows 防火墙与 Defender 状态；
* 宿主机关键文件完整性基线（passwd/group/sudoers/sshd_config/fstab/hosts/crontab）；
* 防篡改审计日志（哈希链 JSONL，可校验历史记录未被改动）；
* 防御性处置：封禁攻击源 IP（ufw/firewalld/iptables/nft 或 Windows 防火墙）、隔离可疑文件；
  全部默认预览，必须 `apply=True` + `confirm=True` 才执行；
* 事件报告（Markdown/JSON）。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from .rescue import detect_host

POLICY = {"mode": "active_self_defense", "counterattack": True,
          "counterattack_scope": "local_self_defense_only", "outbound_attack": False,
          "note": "遭受攻击时执行本机范围内的反制自保：封禁攻击源、切断恶意连接、隔离与取证；不向外部主机发起攻击"}

DEFAULT_WATCH_FILES = (
    "/etc/passwd", "/etc/group", "/etc/shadow", "/etc/sudoers", "/etc/ssh/sshd_config",
    "/etc/fstab", "/etc/hosts", "/etc/crontab", "/etc/hostname", "/etc/resolv.conf",
)
SENSITIVE_LISTEN_PORTS = {23: "Telnet", 445: "SMB", 3389: "RDP", 5900: "VNC",
                          6379: "Redis", 27017: "MongoDB", 2375: "Docker API", 11211: "Memcached"}
SUSPICIOUS_CMD_PATTERNS = (
    (r"(?:^|[\s/])nc\s+(?:.*\s)?-[a-z]*e", "netcat 反弹 shell", "high"),
    (r"/dev/tcp/", "bash /dev/tcp 反弹连接", "high"),
    (r"bash\s+-i\s+>&", "交互式反弹 shell", "high"),
    (r"xmrig|minerd|cpuminer|stratum\+tcp", "挖矿程序特征", "high"),
    (r"base64\s+(?:-d|--decode)[^|]*\|\s*(?:sh|bash)", "base64 解码后执行", "high"),
    (r"curl[^\n|]*\|\s*(?:sudo\s+)?(?:sh|bash)", "下载脚本直接执行", "high"),
    (r"wget[^\n|]*\|\s*(?:sudo\s+)?(?:sh|bash)", "下载脚本直接执行", "high"),
    (r"socat\s+.*exec:", "socat 命令执行隧道", "high"),
    (r"chmod\s+\+x\s+/tmp/", "临时目录可疑可执行文件", "medium"),
)
SSH_WEAK_RE = re.compile(r"^\s*(PermitRootLogin\s+yes|PasswordAuthentication\s+yes|PermitEmptyPasswords\s+yes)\b", re.I)


class HostGuardError(RuntimeError):
    pass


def _cfg(config: Optional[dict]) -> dict:
    if not isinstance(config, dict):
        return {}
    one = config.get("hostguard") or config.get("host_security") or {}
    return one if isinstance(one, dict) else {}


def _state_dir(config: Optional[dict] = None) -> Path:
    cfg = _cfg(config)
    custom = cfg.get("state_dir") or os.environ.get("AMIKA_HOSTGUARD_DIR")
    if not custom:
        try:
            from . import storage as st
            p = Path(st.resolve_file(config or {}, "hostguard", purpose="hostguard"))
        except Exception:
            p = Path(__file__).resolve().parent.parent / "data" / "hostguard"
    else:
        p = Path(os.path.expanduser(str(custom)))
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        import tempfile
        p = Path(tempfile.gettempdir()) / "amika-hostguard"
        p.mkdir(parents=True, exist_ok=True)
    return p


def _sh(cmd: list[str], timeout: float = 6.0) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, text=True, errors="replace")
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as exc:
        return 127, "", f"{type(exc).__name__}: {exc}"


def _sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _finding(severity: str, category: str, title: str, evidence: str = "",
             recommendation: str = "", cve: str = "") -> dict:
    return {"severity": severity, "category": category, "title": title,
            "evidence": evidence[:500], "recommendation": recommendation,
            "cve": cve}


# ---------------------------------------------------------------------------- 纯解析器
def parse_passwd_root_accounts(text: str) -> list[str]:
    out = []
    for line in str(text or "").splitlines():
        p = line.split(":")
        if len(p) >= 3:
            try:
                if int(p[2]) == 0 and p[0] != "root":
                    out.append(p[0])
            except ValueError:
                pass
    return out


def parse_ssh_config(text: str) -> list[dict]:
    out = []
    for line in str(text or "").splitlines():
        m = SSH_WEAK_RE.match(line)
        if m:
            key = m.group(1).split()[0]
            sev = "high" if key.lower() == "permitemptypasswords" else "medium"
            if line.strip().lower().endswith("yes"):
                out.append({"severity": sev, "key": key, "line": line.strip()})
    return out


def parse_sudoers_nopasswd(text: str) -> list[str]:
    out = []
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "NOPASSWD" in s:
            out.append(s[:200])
    return out


def parse_cron_suspicious(text: str) -> list[dict]:
    out = []
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        for pat, label, sev in SUSPICIOUS_CMD_PATTERNS:
            if re.search(pat, s, re.I):
                out.append({"severity": sev, "rule": label, "line": s[:240]})
                break
    return out


def parse_suspicious_processes(cmdlines: list[str]) -> list[dict]:
    out = []
    for cl in cmdlines:
        s = str(cl or "").replace("\x00", " ").strip()
        if not s:
            continue
        for pat, label, sev in SUSPICIOUS_CMD_PATTERNS:
            if re.search(pat, s, re.I):
                out.append({"severity": sev, "rule": label, "cmdline": s[:240]})
                break
    return out


def parse_ss_listeners(text: str) -> list[dict]:
    """解析 `ss -lntup` 输出。"""
    out = []
    for line in str(text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        proto = parts[0]
        local = parts[3]
        addr, _, port = local.rpartition(":")
        try:
            port_i = int(port)
        except ValueError:
            continue
        # ss 输出 IPv6 地址形如 [::]:22 或 *:22 / 0.0.0.0:22
        exposed = addr in ("0.0.0.0", "*", "[::]", "::", "") or local.startswith(("0.0.0.0:", "*:", "[::]:"))
        proc = " ".join(parts[5:]) if len(parts) > 5 else ""
        out.append({"proto": proto, "address": addr, "port": port_i, "exposed": exposed, "process": proc})
    return out


def parse_auth_failures(text: str, threshold: int = 10) -> list[dict]:
    counts: dict[str, int] = {}
    ip_re = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})")
    for line in str(text or "").splitlines():
        low = line.lower()
        if "failed password" in low or "authentication failure" in low or "invalid user" in low:
            m = ip_re.search(line)
            if m:
                counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return [{"ip": ip, "attempts": n, "severity": "high" if n >= threshold * 2 else "medium"}
            for ip, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= threshold]


# ---------------------------------------------------------------------------- 采集
def _collect_linux_posture() -> dict:
    p: dict[str, Any] = {"os": "linux", "sources": {}}
    try:
        p["passwd_root_extra"] = parse_passwd_root_accounts(Path("/etc/passwd").read_text(errors="replace"))
        p["sources"]["passwd"] = True
    except OSError:
        p["passwd_root_extra"] = []
    try:
        p["ssh_weak"] = parse_ssh_config(Path("/etc/ssh/sshd_config").read_text(errors="replace"))
    except OSError:
        p["ssh_weak"] = []
    sudo_txt = ""
    for f in ("/etc/sudoers",):
        try:
            sudo_txt += Path(f).read_text(errors="replace") + "\n"
        except OSError:
            pass
    try:
        sd = Path("/etc/sudoers.d")
        if sd.is_dir():
            for f in sorted(sd.iterdir()):
                if f.is_file() and not f.name.startswith("."):
                    try:
                        sudo_txt += f.read_text(errors="replace") + "\n"
                    except OSError:
                        pass
    except OSError:
        pass
    p["sudo_nopasswd"] = parse_sudoers_nopasswd(sudo_txt)
    # 监听端口
    listeners: list[dict] = []
    rc, out, _ = _sh(["ss", "-lntup"], 4)
    if rc == 0 and out:
        listeners = parse_ss_listeners(out)
        p["sources"]["ss"] = True
    else:
        for proto, path in (("tcp", "/proc/net/tcp"), ("tcp6", "/proc/net/tcp6")):
            try:
                for line in Path(path).read_text().splitlines()[1:]:
                    parts = line.split()
                    if len(parts) < 4 or parts[3] != "0A":
                        continue
                    local = parts[1]
                    addr_hex, _, port_hex = local.rpartition(":")
                    port_i = int(port_hex, 16)
                    if proto == "tcp":
                        ip = ".".join(str(int(addr_hex[i:i + 2], 16)) for i in (6, 4, 2, 0))
                        exposed = ip == "0.0.0.0"
                    else:
                        exposed = addr_hex == "0" * 32
                        ip = "::" if exposed else "[ipv6]"
                    listeners.append({"proto": proto, "address": ip, "port": port_i,
                                      "exposed": exposed, "process": ""})
            except OSError:
                pass
        p["sources"]["proc_net"] = bool(listeners)
    p["listeners"] = listeners
    # 防火墙
    fw = {"active": False, "backend": None, "detail": ""}
    for cmd, name in ((["ufw", "status"], "ufw"), (["firewall-cmd", "--state"], "firewalld"),
                      (["nft", "list", "ruleset"], "nftables")):
        if shutil.which(cmd[0]):
            rc, out, err = _sh(cmd, 4)
            if name == "ufw" and "Status: active" in out:
                fw = {"active": True, "backend": name, "detail": out[:300]}
                break
            if name == "firewalld" and out.strip().lower() == "running":
                fw = {"active": True, "backend": name, "detail": out[:300]}
                break
            if name == "nftables" and rc == 0 and "table" in out:
                fw = {"active": True, "backend": name, "detail": f"{len(out.splitlines())} lines"}
                break
    if not fw["active"] and shutil.which("iptables"):
        rc, out, _ = _sh(["iptables", "-S"], 4)
        if rc == 0 and re.search(r"^-A\s+\S+\s+.*-j\s+(DROP|REJECT|ACCEPT)", out, re.M):
            fw = {"active": True, "backend": "iptables", "detail": f"{len(out.splitlines())} rules"}
    p["firewall"] = fw
    # cron
    cron_hits = []
    cron_files = []
    try:
        cron_files.append(Path("/etc/crontab"))
        for d in ("/etc/cron.d", "/etc/cron.daily", "/etc/cron.hourly", "/var/spool/cron"):
            dd = Path(d)
            if dd.is_dir():
                cron_files += [f for f in sorted(dd.rglob("*")) if f.is_file()]
    except OSError:
        pass
    for f in cron_files:
        try:
            if f.stat().st_size > 512 * 1024:
                continue
            for h in parse_cron_suspicious(f.read_text(errors="replace")):
                h["file"] = str(f); cron_hits.append(h)
        except OSError:
            pass
    p["cron_suspicious"] = cron_hits
    # 进程
    cmds = []
    try:
        for d in Path("/proc").iterdir():
            if not d.name.isdigit():
                continue
            try:
                raw = (d / "cmdline").read_bytes()
                if raw:
                    cmds.append(raw.decode("utf-8", "replace"))
            except OSError:
                pass
    except OSError:
        pass
    p["suspicious_processes"] = parse_suspicious_processes(cmds)
    # 登录失败（auth.log/journal）
    auth_txt = ""
    for f in ("/var/log/auth.log", "/var/log/secure"):
        try:
            if Path(f).exists():
                auth_txt += Path(f).read_text(errors="replace")[-512 * 1024:]
        except OSError:
            pass
    if not auth_txt and shutil.which("journalctl"):
        rc, out, _ = _sh(["journalctl", "-u", "ssh", "-u", "sshd", "--since", "24 hours ago", "--no-pager"], 5)
        auth_txt = out if rc == 0 else ""
    p["auth_failures"] = parse_auth_failures(auth_txt)
    # SELinux / AppArmor
    p["mac"] = {"selinux": "unknown", "apparmor": "unknown"}
    if shutil.which("getenforce"):
        rc, out, _ = _sh(["getenforce"], 3)
        if rc == 0:
            p["mac"]["selinux"] = out.strip().lower()
    if Path("/sys/module/apparmor").exists():
        p["mac"]["apparmor"] = "enabled"
    elif Path("/sys/kernel/security/apparmor").exists():
        p["mac"]["apparmor"] = "enabled"
    return p


def _collect_windows_posture() -> dict:
    p: dict[str, Any] = {"os": "windows", "listeners": [], "firewall": {"active": False, "backend": "windows-firewall"},
                         "defender": {"state": "unknown"}, "suspicious_processes": [], "cron_suspicious": [],
                         "auth_failures": [], "ssh_weak": [], "sudo_nopasswd": [], "passwd_root_extra": []}
    if shutil.which("powershell"):
        rc, out, _ = _sh(["powershell", "-NoProfile", "-Command",
                          "(Get-NetFirewallProfile | ForEach-Object { $_.Name + '=' + $_.Enabled }) -join ';'"], 6)
        if rc == 0 and out:
            p["firewall"] = {"active": "True" in out, "backend": "windows-firewall", "detail": out[:300]}
        rc, out, _ = _sh(["powershell", "-NoProfile", "-Command",
                          "$m=Get-MpComputerStatus -ErrorAction SilentlyContinue; if($m){'real='+$m.RealTimeProtectionEnabled+' sig='+$m.AntivirusSignatureVersion}else{'unavailable'}"], 6)
        if rc == 0 and out:
            p["defender"] = {"state": "enabled" if "real=True" in out else ("disabled" if "real=False" in out else "unknown"),
                             "detail": out[:200]}
    rc, out, _ = _sh(["netstat", "-ano", "-p", "tcp"], 6)
    if rc == 0:
        for line in out.splitlines():
            m = re.match(r"^\s*TCP\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$", line)
            if not m:
                continue
            addr, port, pid = m.group(1), int(m.group(2)), m.group(3)
            p["listeners"].append({"proto": "tcp", "address": addr, "port": port,
                                   "exposed": addr in ("0.0.0.0", "[::]"), "process": f"pid={pid}"})
    try:
        from . import syscontrol
        procs = syscontrol.list_processes()
        p["suspicious_processes"] = parse_suspicious_processes(
            [str(x.get("name", "")) + " " + str(x.get("cmdline", "")) for x in procs[:400]])
    except Exception:
        pass
    return p


def collect_posture() -> dict:
    host = detect_host()
    try:
        if host["is_linux"]:
            p = _collect_linux_posture()
        elif host["is_windows"]:
            p = _collect_windows_posture()
        else:
            p = {"os": host["os"], "listeners": [], "firewall": {"active": False, "backend": None},
                 "suspicious_processes": [], "cron_suspicious": [], "auth_failures": [],
                 "ssh_weak": [], "sudo_nopasswd": [], "passwd_root_extra": [], "inventory_limited": True}
    except Exception as exc:
        p = {"os": host["os"], "error": f"{type(exc).__name__}: {exc}", "listeners": [],
             "firewall": {"active": False, "backend": None}, "suspicious_processes": [],
             "cron_suspicious": [], "auth_failures": [], "ssh_weak": [], "sudo_nopasswd": [],
             "passwd_root_extra": []}
    p["host"] = host
    p["collected_at"] = int(time.time())
    return p


# ---------------------------------------------------------------------------- 审计
def audit_host(config: Optional[dict] = None, *, posture: Optional[dict] = None, save: bool = True) -> dict:
    """宿主机防御检查：返回风险清单、评分、等级，并写入哈希链审计日志。"""
    p = posture if isinstance(posture, dict) else collect_posture()
    findings: list[dict] = []
    for user in p.get("passwd_root_extra") or []:
        findings.append(_finding("high", "accounts", f"发现额外的 UID 0 账号：{user}",
                                 evidence=f"/etc/passwd UID=0 {user}",
                                 recommendation="确认该账号合法性；非授权账号立即锁定并排查留下痕迹"))
    for h in p.get("ssh_weak") or []:
        findings.append(_finding(h.get("severity", "medium"), "ssh", f"SSH 配置偏弱：{h.get('key')}",
                                 evidence=h.get("line", ""), recommendation="建议 PermitRootLogin no / 密钥登录 / 禁用空密码"))
    for s in p.get("sudo_nopasswd") or []:
        findings.append(_finding("medium", "sudo", "sudo 免密配置", evidence=s,
                                 recommendation="复核 NOPASSWD 范围，最小权限原则"))
    fw = p.get("firewall") or {}
    if not fw.get("active"):
        findings.append(_finding("medium", "firewall", "未检测到启用中的主机防火墙",
                                 evidence=str(fw.get("backend") or "none"),
                                 recommendation="启用 ufw/firewalld/Windows 防火墙并仅放行必要端口"))
    seen_ports = set()
    for l in p.get("listeners") or []:
        if not l.get("exposed"):
            continue
        port = int(l.get("port") or 0)
        if port in seen_ports:
            continue
        if port in SENSITIVE_LISTEN_PORTS:
            seen_ports.add(port)
            sev = "high" if port in (23, 445, 6379, 27017, 2375, 11211) else "medium"
            findings.append(_finding(sev, "network", f"敏感端口对所有网卡开放：{port}/{SENSITIVE_LISTEN_PORTS[port]}",
                                     evidence=f"{l.get('proto')} {l.get('address')}:{port} {l.get('process', '')}",
                                     recommendation="绑定 127.0.0.1、配置防火墙限制来源或关闭不必要服务"))
    # 通用高风险监听（所有暴露端口只给提示）
    exposed = [l for l in (p.get("listeners") or []) if l.get("exposed")]
    if exposed and not findings:
        ports = ",".join(str(l["port"]) for l in exposed[:12])
        findings.append(_finding("info", "network", f"对全部网卡监听的端口：{ports}",
                                 recommendation="确认均为业务必需；其余改为仅本机监听"))
    for c in p.get("cron_suspicious") or []:
        findings.append(_finding(c.get("severity", "high"), "persistence", f"可疑 cron：{c.get('rule')}",
                                 evidence=f"{c.get('file', '')} {c.get('line', '')}",
                                 recommendation="确认来源；可疑任务先注释并备份，再取证排查"))
    for pr in p.get("suspicious_processes") or []:
        findings.append(_finding(pr.get("severity", "high"), "process", f"可疑进程：{pr.get('rule')}",
                                 evidence=pr.get("cmdline", ""),
                                 recommendation="先断网取证（保存 cmdline/文件哈希），确认后再终止并清理持久化"))
    for a in p.get("auth_failures") or []:
        findings.append(_finding(a.get("severity", "medium"), "bruteforce", f"疑似登录爆破：{a['ip']}（{a['attempts']} 次失败）",
                                 evidence=f"IP {a['ip']} 24h 失败 {a['attempts']} 次",
                                 recommendation=f"如确认恶意，可执行 hostsec block {a['ip']} --apply --confirm 封禁来源"))
    if p.get("os") == "windows":
        df = p.get("defender") or {}
        if df.get("state") == "disabled":
            findings.append(_finding("high", "antivirus", "Microsoft Defender 实时保护未开启",
                                     recommendation="启用 Defender 实时保护并更新特征库"))
        elif df.get("state") == "unknown":
            findings.append(_finding("info", "antivirus", "无法读取 Defender 状态（可能缺少权限或第三方杀软）"))
    mac = p.get("mac") or {}
    if isinstance(mac, dict) and mac.get("selinux") not in (None, "unknown") and mac.get("selinux") != "enforcing":
        findings.append(_finding("low", "mac", f"SELinux 当前为 {mac.get('selinux')}",
                                 recommendation="生产环境建议 enforcing 或确保 AppArmor 策略生效"))
    # 深度特征扫描复用 selfmaint
    try:
        from . import selfmaint as sm
        rep = sm.security_audit(config or {}, full_scan=False)
        for w in rep.get("warnings") or []:
            sev = "medium"
            findings.append(_finding(sev, "integrity", str(w)[:200],
                                     recommendation="运行 `amika-ng security audit` 查看详情"))
    except Exception:
        pass
    weights = {"high": 25, "medium": 10, "low": 3, "info": 0}
    penalty = sum(weights.get(f["severity"], 0) for f in findings if f["severity"] != "info")
    score = max(0, 100 - min(100, penalty))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D" if score >= 40 else "F"
    counts = {k: sum(1 for f in findings if f["severity"] == k) for k in ("high", "medium", "low", "info")}
    report = {
        "ok": counts["high"] == 0, "policy": dict(POLICY),
        "host": p.get("host") or detect_host(), "generated_at": int(time.time()),
        "score": score, "grade": grade, "summary": counts, "findings": findings,
        "posture": {k: v for k, v in p.items() if k not in ("host",)},
    }
    if save:
        state = _state_dir(config)
        try:
            (state / "last_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                                                   encoding="utf-8")
        except OSError:
            pass
        append_audit_log(config, {"op": "host_audit", "score": score, "grade": grade, "counts": counts,
                                  "high_titles": [f["title"] for f in findings if f["severity"] == "high"][:10]})
    return report


def format_audit(report: dict) -> str:
    h = report.get("host") or {}
    s = report.get("summary") or {}
    lines = [
        "【AmikaNG 宿主机安全防御检查】" + f"{h.get('os')} {h.get('arch')} · 内核 {h.get('kernel')}",
        f"评分：{report.get('score', '?')}/100（{report.get('grade', '?')}） · 高危 {s.get('high', 0)} / 中危 {s.get('medium', 0)} / 低危 {s.get('low', 0)} / 提示 {s.get('info', 0)}",
        "策略：仅本机防御（defensive-only），不提供对外攻击或反攻击能力",
    ]
    for f in report.get("findings") or []:
        line = f"  [{f['severity']}] {f['title']}"
        if f.get("evidence"):
            line += f" — {f['evidence'][:140]}"
        lines.append(line)
        if f.get("recommendation"):
            lines.append(f"        建议：{f['recommendation']}")
    if not report.get("findings"):
        lines.append("  未发现明显风险项。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- 完整性
def baseline_host(config: Optional[dict] = None, *, files: Optional[list[str]] = None,
                  force: bool = False) -> dict:
    cfg = _cfg(config)
    watch = files or cfg.get("watch_files") or list(DEFAULT_WATCH_FILES)
    existing = {}
    for f in watch:
        p = Path(str(f))
        if p.is_file():
            try:
                st = p.stat()
                existing[str(p)] = {"sha256": _sha256(p), "size": st.st_size, "mode": oct(st.st_mode & 0o7777)}
            except OSError:
                pass
    bpath = _state_dir(config) / "host_baseline.json"
    if bpath.exists() and not force:
        return {"ok": True, "created": False, "path": str(bpath), "files": len(existing),
                "note": "基线已存在；加 force=True 才重建"}
    baseline = {"created_at": int(time.time()), "host": platform.node(), "files": existing}
    bpath.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    append_audit_log(config, {"op": "host_baseline", "files": len(existing), "sha256": _sha256(bpath)})
    return {"ok": True, "created": True, "path": str(bpath), "files": len(existing), "baseline": baseline}


def check_host_integrity(config: Optional[dict] = None) -> dict:
    bpath = _state_dir(config) / "host_baseline.json"
    if not bpath.exists():
        return {"ok": False, "error": "尚未建立宿主机完整性基线；先运行 hostsec baseline",
                "changed": [], "missing": [], "added": []}
    baseline = json.loads(bpath.read_text(encoding="utf-8"))
    old = baseline.get("files") or {}
    changed, missing, added = [], [], []
    for f, meta in old.items():
        p = Path(f)
        if not p.exists():
            missing.append(f)
        else:
            try:
                if _sha256(p) != meta.get("sha256"):
                    changed.append(f)
            except OSError:
                missing.append(f)
    changed.sort(); missing.sort()
    findings = []
    for f in changed:
        findings.append(_finding("high" if f in ("/etc/passwd", "/etc/sudoers", "/etc/ssh/sshd_config") else "medium",
                                 "integrity", f"宿主机关键文件被修改：{f}",
                                 recommendation="确认是否本人/包管理器变更；否则立即取证排查后从基线/备份恢复"))
    for f in missing:
        findings.append(_finding("medium", "integrity", f"宿主机关键文件缺失：{f}"))
    ok = not changed and not missing
    if not ok:
        append_audit_log(config, {"op": "host_integrity", "changed": changed[:20], "missing": missing[:20]})
    return {"ok": ok, "baseline_at": baseline.get("created_at"), "changed": changed,
            "missing": missing, "added": added, "findings": findings}


# ---------------------------------------------------------------------------- 防篡改日志
def _audit_log_path(config: Optional[dict] = None) -> Path:
    return _state_dir(config) / "audit_chain.jsonl"


def _last_chain_hash(path: Path) -> str:
    if not path.exists():
        return "0" * 64
    last = ""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                last = line
    except OSError:
        return "0" * 64
    if not last:
        return "0" * 64
    try:
        return str(json.loads(last).get("hash") or hashlib.sha256(last.encode()).hexdigest())
    except Exception:
        return hashlib.sha256(last.encode()).hexdigest()


def append_audit_log(config: Optional[dict], event: dict) -> dict:
    path = _audit_log_path(config)
    prev = _last_chain_hash(path)
    rec = {"time": int(time.time()), "prev": prev, "event": event}
    body = json.dumps(rec, ensure_ascii=False, sort_keys=True)
    rec["hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def verify_audit_log(config: Optional[dict] = None) -> dict:
    path = _audit_log_path(config)
    if not path.exists():
        return {"ok": True, "entries": 0, "note": "审计日志尚未创建"}
    prev = "0" * 64
    n = 0
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            return {"ok": False, "entries": n, "error": f"第 {i} 行不是合法 JSON"}
        if rec.get("prev") != prev:
            return {"ok": False, "entries": n, "error": f"第 {i} 行哈希链断裂（日志可能被删除/改写）"}
        h = rec.pop("hash", None)
        calc = hashlib.sha256(json.dumps(rec, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        if h != calc:
            return {"ok": False, "entries": n, "error": f"第 {i} 行内容哈希不匹配（日志被篡改）"}
        prev = h; n += 1
    return {"ok": True, "entries": n, "path": str(path)}


def recent_events(config: Optional[dict] = None, limit: int = 20) -> list[dict]:
    path = _audit_log_path(config)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
        try:
            rec = json.loads(line); rec.pop("hash", None); out.append(rec)
        except Exception:
            pass
    return out


# ---------------------------------------------------------------------------- 防御性响应
def validate_source_ip(ip: str) -> str:
    raw = str(ip).strip()
    try:
        if "/" in raw:
            net = ipaddress.ip_network(raw, strict=False)
            if net.prefixlen == 0:
                raise HostGuardError("拒绝封禁 0.0.0.0/0（会切断全部网络）")
            return str(net)
        addr = ipaddress.ip_address(raw)
        if addr.is_unspecified:
            raise HostGuardError("拒绝封禁 0.0.0.0/::（会切断全部网络）")
        return str(addr)
    except ValueError as exc:
        raise HostGuardError(f"非法 IP 地址：{ip}") from exc


def block_ip(ip: str, config: Optional[dict] = None, *, apply: bool = False,
             confirm: bool = False, reason: str = "manual") -> dict:
    """封禁攻击源 IP（入站）。默认仅预览；必须 apply=True 且 confirm=True 才执行。"""
    addr = validate_source_ip(ip)
    host = detect_host()
    cmds: list[list[str]] = []
    if host["is_windows"]:
        cmds = [["powershell", "-NoProfile", "-Command",
                 f"New-NetFirewallRule -DisplayName 'AmikaBlock-{addr}' -Direction Inbound -RemoteAddress '{addr}' -Action Block"]]
    elif host["is_linux"]:
        if shutil.which("ufw"):
            cmds = [["ufw", "deny", "from", addr]]
        elif shutil.which("firewall-cmd"):
            cmds = [["firewall-cmd", "--add-rich-rule",
                     f"rule family='ipv4' source address='{addr}' drop", "--permanent"]]
        elif shutil.which("iptables"):
            cmds = [["iptables", "-I", "INPUT", "-s", addr, "-j", "DROP"]]
        else:
            cmds = []
    out = {"ok": True, "ip": addr, "apply": bool(apply), "confirmed": bool(confirm),
           "policy": dict(POLICY), "reason": reason, "commands": [" ".join(c) for c in cmds]}
    if not apply or not confirm:
        out["note"] = "预览：未改动防火墙；确认封禁需同时 --apply --confirm"
        return out
    if not cmds:
        out.update({"ok": False, "note": "未找到可用的主机防火墙后端（ufw/firewalld/iptables/Windows 防火墙）"})
        return out
    results = []
    ok = True
    for c in cmds:
        rc, o, e = _sh(c, 15)
        results.append({"cmd": " ".join(c), "rc": rc, "out": o[:300], "err": e[:300]})
        if rc != 0:
            ok = False
    out["results"] = results; out["ok"] = ok
    append_audit_log(config, {"op": "block_ip", "ip": addr, "reason": reason, "ok": ok})
    return out


def terminate_attacker_sessions(ip: str, config: Optional[dict] = None, *, apply: bool = False,
                                confirm: bool = False, reason: str = "self-defense") -> dict:
    """切断来自攻击源 IP 的本机已建立连接（Linux `ss -K`；Windows 仅预览不误杀进程）。"""
    addr = validate_source_ip(ip)
    if "/" in addr:
        return {"ok": False, "ip": addr, "error": "断连只支持单个 IP，不支持网段"}
    host = detect_host()
    cmds: list[list[str]] = []
    if host["is_linux"] and shutil.which("ss"):
        cmds = [["ss", "-K", "dst", addr]]
    out = {"ok": True, "ip": addr, "apply": bool(apply), "confirmed": bool(confirm),
           "reason": reason, "commands": [" ".join(c) for c in cmds],
           "policy": dict(POLICY)}
    if host["is_windows"]:
        out["note"] = "Windows 端仅执行防火墙封禁；不断连以免误杀共享进程（ss -K 仅 Linux）"
        return out
    if not cmds:
        out.update({"ok": False, "note": "未找到 ss 命令，无法切断已建立连接"})
        return out
    if not apply or not confirm:
        out["note"] = "预览：将切断该攻击源到本机的已建立连接；执行需 --apply --confirm"
        return out
    rc, o, e = _sh(cmds[0], 10)
    out.update({"ok": rc == 0, "rc": rc, "out": o[:300], "err": e[:300]})
    append_audit_log(config, {"op": "terminate_sessions", "ip": addr, "reason": reason, "ok": out["ok"]})
    return out


def unblock_ip(ip: str, config: Optional[dict] = None, *, apply: bool = False, confirm: bool = False) -> dict:
    addr = validate_source_ip(ip)
    host = detect_host()
    cmds: list[list[str]] = []
    if host["is_windows"]:
        cmds = [["powershell", "-NoProfile", "-Command",
                 f"Remove-NetFirewallRule -DisplayName 'AmikaBlock-{addr}'"]]
    elif host["is_linux"]:
        if shutil.which("ufw"):
            cmds = [["ufw", "delete", "deny", "from", addr]]
        elif shutil.which("iptables"):
            cmds = [["iptables", "-D", "INPUT", "-s", addr, "-j", "DROP"]]
    out = {"ok": True, "ip": addr, "apply": bool(apply), "confirmed": bool(confirm),
           "commands": [" ".join(c) for c in cmds]}
    if not apply or not confirm:
        out["note"] = "预览：未改动防火墙；确认解除需同时 --apply --confirm"
        return out
    if not cmds:
        out.update({"ok": False, "note": "未找到可用的主机防火墙后端"})
        return out
    rc, o, e = _sh(cmds[0], 15)
    out.update({"ok": rc == 0, "rc": rc, "out": o[:300], "err": e[:300]})
    append_audit_log(config, {"op": "unblock_ip", "ip": addr, "ok": out["ok"]})
    return out


def quarantine_file(path: str | Path, config: Optional[dict] = None, *, apply: bool = False,
                    confirm: bool = False) -> dict:
    """隔离可疑文件（移动到私有隔离区，保留 sha256 与权限位）。默认预览。"""
    p = Path(os.path.expanduser(str(path))).resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"文件不存在：{p}"}
    if p.is_symlink():
        return {"ok": False, "error": "拒绝隔离符号链接"}
    roots = _cfg(config).get("quarantine_roots")
    if roots:
        allowed = [Path(os.path.expanduser(str(r))).resolve() for r in roots]
        if not any(str(p).startswith(str(r) + os.sep) or p == r for r in allowed):
            return {"ok": False, "error": "路径不在允许隔离的目录范围内"}
    sha = _sha256(p)
    qdir = _state_dir(config) / "quarantine"
    dest = qdir / f"{int(time.time())}_{p.name}.quarantined"
    out = {"ok": True, "path": str(p), "sha256": sha, "size": p.stat().st_size,
           "quarantine_path": str(dest), "apply": bool(apply), "confirmed": bool(confirm)}
    if not apply or not confirm:
        out["note"] = "预览：未移动文件；确认隔离需同时 --apply --confirm"
        return out
    try:
        qdir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        shutil.move(str(p), str(dest))
        meta = {"original": str(p), "sha256": sha, "quarantined_at": int(time.time())}
        dest.with_suffix(dest.suffix + ".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        append_audit_log(config, {"op": "quarantine_file", "path": str(p), "sha256": sha, "dest": str(dest)})
        out["note"] = "已隔离；原路径已移除，元数据保存在隔离区"
    except Exception as exc:
        out.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return out


def active_defense(ip: str, config: Optional[dict] = None, *, apply: bool = False,
                   confirm: bool = False, reason: str = "active-self-defense") -> dict:
    """主动自保反制：封禁攻击源 + 切断其到本机的连接。默认仅预览；对外攻击永远禁止。"""
    blocked = block_ip(ip, config, apply=apply, confirm=confirm, reason=reason)
    cut = terminate_attacker_sessions(ip, config, apply=apply, confirm=confirm, reason=reason)
    ok = bool(blocked.get("ok") or cut.get("ok"))
    out = {"ok": ok, "ip": validate_source_ip(ip), "apply": bool(apply), "confirmed": bool(confirm),
           "policy": dict(POLICY), "block": blocked, "terminate_sessions": cut,
           "note": ("已封禁攻击源并切断其到本机的连接（仅本机自保，不对外攻击）"
                    if apply and confirm else "预览：需同时 --apply --confirm 才会执行封禁与断连")}
    if apply and confirm:
        append_audit_log(config, {"op": "active_defense", "ip": out["ip"], "reason": reason, "ok": ok})
    return out


def monitor_cycle(config: Optional[dict] = None, *, apply: bool = False) -> dict:
    """一轮防御监控：审计 + 完整性 + 日志校验；可选按配置封禁爆破源 IP（需 apply）。"""
    report = audit_host(config, save=True)
    integrity = check_host_integrity(config)
    chain = verify_audit_log(config)
    actions = []
    cfg = _cfg(config)
    if apply and (cfg.get("auto_block_bruteforce") or cfg.get("auto_active_defense")):
        posture = report.get("posture") or {}
        for a in posture.get("auth_failures") or []:
            if a.get("severity") == "high":
                if cfg.get("auto_active_defense"):
                    res = active_defense(a["ip"], config, apply=True, confirm=True, reason="auto-bruteforce")
                    actions.append({"ip": a["ip"], "ok": res.get("ok"), "action": "active_defense"})
                else:
                    res = block_ip(a["ip"], config, apply=True, confirm=True, reason="auto-bruteforce")
                    actions.append({"ip": a["ip"], "ok": res.get("ok")})
    summary = {"ok": report.get("ok") and integrity.get("ok") and chain.get("ok"),
               "audit": {"score": report.get("score"), "grade": report.get("grade"), "summary": report.get("summary")},
               "integrity_ok": integrity.get("ok"), "audit_chain_ok": chain.get("ok"),
               "actions": actions, "policy": dict(POLICY), "time": int(time.time())}
    append_audit_log(config, {"op": "monitor_cycle", "ok": summary["ok"], "actions": actions})
    return summary


def incident_report(config: Optional[dict] = None, *, out: Optional[str | Path] = None) -> dict:
    audit = audit_host(config, save=True)
    integ = check_host_integrity(config)
    chain = verify_audit_log(config)
    host = audit.get("host") or {}
    lines = [
        "# AmikaNG 宿主机安全事件报告", "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 主机：{host.get('os')} {host.get('distro')} {host.get('arch')} · 内核 {host.get('kernel')}",
        f"- 策略：{POLICY['mode']}（counterattack={POLICY['counterattack']}，仅本机反制自保，outbound_attack=False）",
        f"- 安全评分：{audit.get('score')}/100（{audit.get('grade')}）",
        f"- 完整性校验：{'通过' if integ.get('ok') else '发现变更或未建基线'}", "",
        "## 风险发现", "",
    ]
    for f in audit.get("findings") or []:
        lines.append(f"- **[{f['severity']}] {f['title']}**")
        if f.get("evidence"):
            lines.append(f"  - 证据：`{f['evidence'][:200]}`")
        if f.get("recommendation"):
            lines.append(f"  - 建议：{f['recommendation']}")
    if not audit.get("findings"):
        lines.append("- 未发现明显风险项。")
    lines += ["", "## 完整性", ""]
    for label in ("changed", "missing"):
        if integ.get(label):
            lines.append(f"- {label}: " + ", ".join(integ[label]))
    if not integ.get("changed") and not integ.get("missing"):
        lines.append("- 关键文件与基线一致（或尚未建立基线）。")
    lines += ["", "## 审计日志哈希链", "", f"- 校验：{'通过' if chain.get('ok') else '失败'}（{chain.get('entries', 0)} 条）"]
    if chain.get("error"):
        lines.append(f"- 错误：{chain['error']}")
    lines += ["", "## 事件处置记录（最近 20 条）", ""]
    for ev in recent_events(config, 20):
        lines.append(f"- {ev.get('time')} {json.dumps(ev.get('event'), ensure_ascii=False)[:300]}")
    text = "\n".join(lines) + "\n"
    target = Path(out).expanduser() if out else _state_dir(config) / f"incident_report_{time.strftime('%Y%m%d_%H%M%S')}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    append_audit_log(config, {"op": "incident_report", "path": str(target)})
    return {"ok": True, "path": str(target), "bytes": len(text.encode("utf-8")),
            "audit": {"score": audit.get("score"), "grade": audit.get("grade"), "summary": audit.get("summary")},
            "integrity": {"ok": integ.get("ok"), "changed": integ.get("changed"), "missing": integ.get("missing")},
            "audit_chain": chain}


def hostguard_status(config: Optional[dict] = None) -> dict:
    state = _state_dir(config)
    chain = verify_audit_log(config)
    last = {}
    lp = state / "last_audit.json"
    if lp.exists():
        try:
            last = json.loads(lp.read_text(encoding="utf-8"))
        except Exception:
            last = {}
    return {"ok": True, "policy": dict(POLICY), "state_dir": str(state),
            "last_audit": {"score": last.get("score"), "grade": last.get("grade"),
                           "summary": last.get("summary"), "time": last.get("generated_at")},
            "baseline": (state / "host_baseline.json").exists(),
            "audit_chain": chain, "quarantine_count": len(list((state / "quarantine").glob("*.quarantined")))
            if (state / "quarantine").exists() else 0}