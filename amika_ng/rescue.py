"""AmikaNG 独立救援内核与宿主机修复（0.24.0）。

目标：把 AmikaNG 的救援能力装进一个**可独立启动的最小 Linux 救援环境**，
默认目标内核版本为 Linux ``7.4.0-rc7``：

* 检测 / 校验本机或随包提供的 Linux 7.4.0-rc7 内核源码或镜像（版本、架构、必要配置项）；
* 生成可启动的救援 initramfs（纯标准库 newc cpio + gzip），内置自研救援代理：
  挂载宿主机根分区、文件系统检查、日志收集、备份/恢复、chroot 修复包管理器与引导；
* 生成 GRUB / systemd-boot 启动项（默认只预览，显式 ``apply=True`` 才写入）；
* 提供 Linux 上的内核构建脚本（下载 → 校验 → tinyconfig 扩展 → 编译 bzImage），
  当前 Windows 主机上不伪造、不冒充已编译内核。

安全边界：救援环境只做本机恢复与防御性修复，不包含任何对外攻击能力。
"""
from __future__ import annotations

import gzip
import hashlib
import io
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

RESCUE_KERNEL_VERSION = "7.4.0-rc7"
RESCUE_KERNEL_NAME = "青龙"
RESCUE_SUFFIX = "-qinglong"
RESCUE_LEGACY_SUFFIX = "-amika"
GRUB_TITLE = f"AmikaNG {RESCUE_KERNEL_NAME}内核（Linux {RESCUE_KERNEL_VERSION} · 独立救援与宿主机修复）"
DEFAULT_INITRAMFS_NAME = f"initramfs-{RESCUE_KERNEL_VERSION}{RESCUE_SUFFIX}.img"
DEFAULT_KERNEL_NAME = f"vmlinuz-{RESCUE_KERNEL_VERSION}{RESCUE_SUFFIX}"

# 支持的救援目标架构：x86_64 使用旧的无后缀资源名，其余架构使用 -<arch> 后缀
SUPPORTED_RESCUE_ARCHES = ("x86_64", "arm64", "armv7")


def normalize_rescue_arch(arch: Optional[str] = None) -> str:
    """把 platform.machine()/uname -m/别名归一化为救援资源架构名。"""
    raw = str(arch or platform.machine() or "").strip().lower()
    if raw in ("x86_64", "amd64", "x64", "em64t"):
        return "x86_64"
    if raw in ("aarch64", "arm64", "aarch64_be", "armv8b", "armv8l"):
        return "arm64"
    if raw.startswith(("armv7", "armv6", "armhf")) or raw in ("arm", "armel"):
        return "armv7"
    if raw in ("riscv64",):
        return "riscv64"
    return raw or "x86_64"


def asset_names(arch: Optional[str] = None, version: str = RESCUE_KERNEL_VERSION) -> dict:
    """按架构返回救援内核/配置/busybox/自研 AI/initramfs 的资源文件名。"""
    a = normalize_rescue_arch(arch)
    suffix = "" if a == "x86_64" else f"-{a}"
    return {
        "arch": a,
        "suffix": suffix,
        "kernel": f"vmlinuz-{version}{RESCUE_SUFFIX}{suffix}",
        "config": f"config-{version}{RESCUE_SUFFIX}{suffix}",
        "busybox": f"busybox-amika{suffix}",
        "ai": f"amika-ai-rescue{suffix}",
        "initramfs": f"initramfs-{version}{RESCUE_SUFFIX}{suffix}.img",
    }

# 独立运行 + 挂载宿主机 ext4/xfs/btrfs + 常见磁盘/串口控制台所需的最小配置
REQUIRED_KCONFIG = (
    "CONFIG_BLK_DEV_INITRD",
    "CONFIG_RD_GZIP",
    "CONFIG_DEVTMPFS",
    "CONFIG_DEVTMPFS_MOUNT",
    "CONFIG_TMPFS",
    "CONFIG_PROC_FS",
    "CONFIG_SYSFS",
    "CONFIG_BINFMT_ELF",
    "CONFIG_EXT4_FS",
    "CONFIG_VFAT_FS",
    "CONFIG_BLK_DEV_SD",
    "CONFIG_ATA",
    "CONFIG_EFI_PARTITION",
    "CONFIG_PRINTK",
    "CONFIG_TTY",
)
RECOMMENDED_KCONFIG = (
    "CONFIG_SQUASHFS",
    "CONFIG_OVERLAY_FS",
    "CONFIG_VIRTIO_BLK",
    "CONFIG_NVME_CORE",
    "CONFIG_E1000",
    "CONFIG_R8169",
    "CONFIG_USB_STORAGE",
    "CONFIG_SERIAL_8250_CONSOLE",
    "CONFIG_FB_EFI",
)

_KERNEL_DIR_CANDIDATES = ("rescue/kernel", "rescue")


class RescueError(RuntimeError):
    pass


def _app_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _state_dir(config: Optional[dict] = None) -> Path:
    cfg = config if isinstance(config, dict) else {}
    sub = cfg.get("rescue") if isinstance(cfg.get("rescue"), dict) else {}
    custom = sub.get("state_dir") or os.environ.get("AMIKA_RESCUE_DIR")
    if not custom:
        try:
            from . import storage as st
            p = Path(st.resolve_file(cfg, "rescue", purpose="rescue"))
        except Exception:
            p = _app_root() / "data" / "rescue"
    else:
        p = Path(os.path.expanduser(str(custom)))
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        import tempfile
        p = Path(tempfile.gettempdir()) / "amika-rescue"
        p.mkdir(parents=True, exist_ok=True)
    return p


def _cfg(config: Optional[dict]) -> dict:
    if not isinstance(config, dict):
        return {}
    r = config.get("rescue")
    return r if isinstance(r, dict) else {}


def _sh(cmd: list[str], timeout: float = 8.0) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, text=True, errors="replace")
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as exc:
        return 127, "", f"{type(exc).__name__}: {exc}"


def detect_host() -> dict:
    """宿主机基础信息（供救援/启动项生成使用）。"""
    system = platform.system().lower()
    arch = platform.machine().lower()
    kernel = platform.release()
    boot_mode = "unknown"
    if system == "linux":
        if Path("/sys/firmware/efi").exists():
            boot_mode = "uefi"
        elif Path("/sys/firmware/efi").exists() or Path("/boot/grub2").exists() or Path("/boot/grub").exists():
            boot_mode = "bios-grub"
        else:
            boot_mode = "bios-or-unknown"
        if shutil.which("lsb_release"):
            rc, out, _ = _sh(["lsb_release", "-ds"], 3)
            distro = out.strip() or "linux"
        else:
            distro = platform.platform()
    elif system == "windows":
        boot_mode = "uefi" if os.environ.get("SystemRoot") and Path(r"C:\Windows\Boot\EFI").exists() else "bios-or-unknown"
        distro = "Windows"
    else:
        distro = platform.platform()
    rescue_arch = normalize_rescue_arch(arch)
    return {
        "os": system, "distro": distro, "arch": arch, "rescue_arch": rescue_arch, "kernel": kernel,
        "boot_mode": boot_mode, "python": platform.python_version(),
        "is_linux": system == "linux", "is_windows": system == "windows",
        "rescue_kernel_target": RESCUE_KERNEL_VERSION,
    }


# ---------------------------------------------------------------------------- 内核校验
def parse_kernel_makefile(path: str | Path) -> Optional[str]:
    """解析 Linux 源码顶层 Makefile 的版本号（如 7.4.0-rc7）。"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    vals: dict[str, str] = {}
    for line in text.splitlines()[:120]:
        m = re.match(r"^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)\s*=\s*(.*)$", line.strip())
        if m:
            vals[m.group(1)] = m.group(2).strip()
    if not all(k in vals for k in ("VERSION", "PATCHLEVEL", "SUBLEVEL")):
        return None
    extra = vals.get("EXTRAVERSION", "")
    if extra and not extra.startswith(("-", "_", ".")):
        extra = "-" + extra
    return f"{vals['VERSION']}.{vals['PATCHLEVEL']}.{vals['SUBLEVEL']}{extra}".strip()


def parse_kconfig(path: str | Path) -> dict[str, bool]:
    out: dict[str, bool] = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^(CONFIG_[A-Z0-9_]+)=(y|m)$", line)
        if m:
            out[m.group(1)] = True
        elif re.match(r"^# CONFIG_[A-Z0-9_]+ is not set$", line):
            out[line.split()[1]] = False
    return out


def inspect_kernel(path: str | Path, *, expected: str = RESCUE_KERNEL_VERSION,
                   arch: Optional[str] = None) -> dict:
    """检查内核源码目录或镜像目录：版本、文件、必要配置是否满足救援启动。"""
    p = Path(path).expanduser()
    if not p.exists():
        return {"ok": False, "path": str(p), "error": "路径不存在", "expected_version": expected}
    root = p if p.is_dir() else p.parent
    version = None
    config_path = None
    image_path = None
    # 1) 源码目录
    mk = root / "Makefile"
    if mk.exists():
        version = parse_kernel_makefile(mk)
    # 2) 已构建目录或 /boot 风格目录
    if version is None:
        for cand in (root / "include" / "config" / "kernel.release",
                     root / "kernel.release", root / "VERSION"):
            if cand.exists():
                try:
                    version = cand.read_text(encoding="utf-8", errors="replace").strip().split()[0]
                    if version:
                        break
                except OSError:
                    pass
    if version is None and p.is_file():
        m = re.search(r"(\d+\.\d+(?:\.\d+)?(?:-rc\d+)?)", p.name)
        if m:
            version = m.group(1)
    if version is None and root.is_dir():
        # 救援包目录通常只带 vmlinuz-7.4.0-rc7-amika / config-7.4.0-rc7-amika
        for cand in sorted(root.iterdir()):
            if not cand.is_file():
                continue
            m = re.match(r"^(?:vmlinuz|config|System\.map)-(\d+\.\d+\.\d+(?:-rc\d+)?)", cand.name)
            if m:
                version = m.group(1)
                break
    # 3) 配置
    names_for_arch = asset_names(arch, expected) if arch else None
    cfg_candidates = [root / ".config"]
    if names_for_arch:
        cfg_candidates.append(root / names_for_arch["config"])
    cfg_candidates += [root / f"config-{version or expected}{RESCUE_LEGACY_SUFFIX}",
                       root / f"config-{version or expected}",
                       root / "boot" / f"config-{version or expected}",
                       root / f"config-{expected}{RESCUE_SUFFIX}",
                       root / f"config-{expected}{RESCUE_LEGACY_SUFFIX}"]
    for cand in cfg_candidates:
        if cand.exists():
            config_path = cand
            break
    kc = parse_kconfig(config_path) if config_path else {}
    missing_req = [k for k in REQUIRED_KCONFIG if not kc.get(k)]
    missing_rec = [k for k in RECOMMENDED_KCONFIG if not kc.get(k)]
    # 4) 镜像
    names = []
    if names_for_arch:
        names.append(names_for_arch["kernel"])
        if names_for_arch["suffix"]:
            names.append(f"vmlinuz-{expected}{RESCUE_LEGACY_SUFFIX}{names_for_arch['suffix']}")
    names += [f"vmlinuz-{expected}{RESCUE_LEGACY_SUFFIX}", f"vmlinuz-{expected}{RESCUE_SUFFIX}",
              f"vmlinuz-{expected}", "bzImage", "vmlinuz", "Image"]
    for base in (root, p if p.is_dir() else root / "boot", root / "boot", p if p.is_file() else root):
        if base.is_file() and base.name.lower().startswith(("vmlinuz", "bzimage", "image")):
            image_path = base
            break
        if base.is_dir():
            for n in names:
                q = base / n
                if q.exists() and q.is_file():
                    image_path = q
                    break
        if image_path:
            break
    if image_path is None and p.is_file() and p.stat().st_size > 1024 * 1024:
        image_path = p
    arch = None
    if image_path:
        rc, out, _ = _sh(["file", str(image_path)], 4)
        if rc == 0:
            low = out.lower()
            for key, val in (("x86-64", "x86_64"), ("aarch64", "arm64"), ("arm64", "arm64"),
                             ("riscv", "riscv64"), ("intel 80386", "x86")):
                if key in low:
                    arch = val
                    break
    version_match = bool(version == expected)
    ok = bool(version_match and config_path and not missing_req and image_path)
    return {
        "ok": ok,
        "path": str(p),
        "version": version,
        "expected_version": expected,
        "expected_arch": normalize_rescue_arch(arch) if arch else None,
        "version_match": version_match,
        "image": str(image_path) if image_path else None,
        "config": str(config_path) if config_path else None,
        "arch": arch,
        "required_missing": missing_req,
        "recommended_missing": missing_rec,
        "config_present": bool(config_path),
        "has_makefile": mk.exists(),
        "note": ("源码/镜像校验通过，可用于救援构建" if ok else
                 "尚未就绪：需要真实的 Linux 7.4.0-rc7 源码或 bzImage、.config 及必要配置项；"
                 "AmikaNG 不会伪造内核二进制"),
    }


def _candidate_kernel_paths(config: Optional[dict]) -> list[Path]:
    cfg = _cfg(config)
    out: list[Path] = []
    for raw in (os.environ.get("AMIKA_RESCUE_KERNEL_DIR"), cfg.get("kernel_dir"), cfg.get("kernel_path")):
        if raw:
            out.append(Path(os.path.expanduser(str(raw))))
    for rel in _KERNEL_DIR_CANDIDATES:
        out.append(_app_root() / rel)
    out.append(_state_dir(config) / "kernel")
    # 随包内置 x86_64 救援内核（vmlinuz/config 扁平放在 amika_ng/assets/）
    out.append(_pkg_root() / "assets")
    return out


def _pkg_root() -> Path:
    return Path(__file__).resolve().parent


def locate_busybox(config: Optional[dict] = None, arch: Optional[str] = None) -> Optional[Path]:
    cfg = _cfg(config)
    if arch is None:
        arch = cfg.get("arch") or detect_host().get("rescue_arch")
    names = asset_names(arch)
    for raw in (cfg.get("busybox_path"), os.environ.get("AMIKA_RESCUE_BUSYBOX")):
        if raw and Path(str(raw)).expanduser().is_file():
            return Path(str(raw)).expanduser()
    assets = _pkg_root() / "assets"
    for p in (assets / names["busybox"], assets / "busybox-amika", assets / "busybox",
              Path("/bin/busybox"), Path("/usr/bin/busybox")):
        if p.is_file():
            return p
    return None


def locate_kernel(config: Optional[dict] = None, arch: Optional[str] = None) -> dict:
    """在配置/环境变量/工程与状态目录中寻找 Linux 7.4.0-rc7 内核或源码（按宿主机架构匹配）。"""
    cfg = _cfg(config)
    expected = str(cfg.get("kernel_version") or RESCUE_KERNEL_VERSION)
    wanted_arch = normalize_rescue_arch(arch or cfg.get("arch") or detect_host().get("rescue_arch"))
    tried = []
    best = None
    for p in _candidate_kernel_paths(config):
        tried.append(str(p))
        if not p.exists():
            continue
        info = inspect_kernel(p, expected=expected, arch=wanted_arch)
        if info.get("ok"):
            return info
        if best is None or (info.get("version") and not best.get("version")):
            best = info
    return best or {"ok": False, "expected_version": expected, "tried": tried,
                    "note": "未找到 Linux 7.4.0-rc7 内核；可运行 `amika-ng rescue build-kernel-script` 在 Linux 构建机编译，"
                            "或用 AMIKA_RESCUE_KERNEL_DIR 指向已准备好的内核目录。"}


# ---------------------------------------------------------------------------- initramfs
_INIT_SCRIPT = r"""#!/bin/sh
# AmikaNG 独立救援 init（Linux 7.4.0-rc7）—— 只读挂载宿主机，默认不自动改盘
export PATH=/opt/amika/bin:/sbin:/bin:/usr/sbin:/usr/bin:/opt/amika/bin
export TERM="${TERM:-linux}"
# 内置静态 busybox：安装 mount/blkid/fsck/tar/sed/grep 等 applet 到 /bin
if [ -x /bin/busybox ]; then
  /bin/busybox --install -s /bin 2>/dev/null || true
fi
mount -t proc proc /proc 2>/dev/null || /bin/busybox mount -t proc proc /proc 2>/dev/null
mount -t sysfs sys /sys 2>/dev/null || /bin/busybox mount -t sysfs sys /sys 2>/dev/null
mount -t devtmpfs dev /dev 2>/dev/null || /bin/busybox mount -t devtmpfs dev /dev 2>/dev/null
if [ -x /opt/amika/qinglong-boot.sh ]; then
  /opt/amika/qinglong-boot.sh
fi
echo "=============================================================="
echo " AmikaNG Rescue · Linux 7.4.0-rc7 · 独立救援环境"
echo " 宿主机根分区由 amika.root=UUID=... 或 amika.root=/dev/sda2 指定"
echo "=============================================================="
ROOT_SPEC="$(cat /proc/cmdline | tr ' ' '\n' | sed -n 's/^amika.root=//p' | tail -n1)"
[ -z "$ROOT_SPEC" ] && ROOT_SPEC="/dev/sda2"
mkdir -p /mnt/host
TRY=""
if [ -e "$ROOT_SPEC" ]; then
  TRY="$ROOT_SPEC"
else
  UUID="$(printf '%s' "$ROOT_SPEC" | sed -n 's/^UUID=//p')"
  if [ -n "$UUID" ]; then
    for d in /dev/sd*[0-9] /dev/nvme*n*p* /dev/vd*[0-9] /dev/mmcblk*p*; do
      [ -b "$d" ] || continue
      u="$(blkid -s UUID -o value "$d" 2>/dev/null)"
      if [ "$u" = "$UUID" ]; then TRY="$d"; break; fi
    done
  fi
fi
[ -z "$TRY" ] && TRY="$ROOT_SPEC"
echo "[amika] 尝试以只读方式挂载宿主机根分区: $TRY"
if [ "$(cat /proc/cmdline | tr ' ' '\n' | grep -c '^amika.fsck=1$')" -gt 0 ] && command -v fsck >/dev/null 2>&1; then
  echo "[amika] 按 amika.fsck=1 要求执行文件系统只读检查（不自动修复）"
  fsck -n "$TRY" || true
fi
mount -o ro "$TRY" /mnt/host 2>/dev/null || mount -o ro,ro "$TRY" /mnt/host 2>/dev/null || true
if mountpoint -q /mnt/host 2>/dev/null; then
  echo "[amika] 宿主机根已只读挂载到 /mnt/host"
  PY=""
  if command -v python3 >/dev/null 2>&1; then PY="$(command -v python3)"; fi
  if [ -z "$PY" ] && [ -x /mnt/host/usr/bin/python3 ]; then PY="/mnt/host/usr/bin/python3"; fi
  if [ -n "$PY" ]; then
    exec "$PY" /opt/amika/rescue_agent.py --root /mnt/host
  else
    echo "[amika] 当前 initramfs 未带 python3；使用纯 busybox 应急救援菜单"
  fi
else
  echo "[amika] 自动挂载失败，请手动：blkid；mount -o ro /dev/sdX2 /mnt/host"
fi
if [ -x /opt/amika/rescue_menu.sh ]; then exec /opt/amika/rescue_menu.sh; fi
exec /bin/sh
"""

_QINGLONG_BOOT = r"""#!/bin/sh
# AmikaNG Rescue · 东方青龙 · 小龙女 开机动画（纯终端 ANSI/字符画）
export TERM="${TERM:-linux}"
C=""; G=""; B=""; R=""
if [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
  C="$(printf '\033[1;36m')"; G="$(printf '\033[1;33m')"
  B="$(printf '\033[1;34m')"; R="$(printf '\033[0m')"
fi
tick() { sleep 0.35 2>/dev/null || sleep 1; }
clear 2>/dev/null || true
printf '%s\n' "" "  [ 东方青龙 · 小龙女 ] 救援模式启动中..." ""
tick
printf '%s' "$C"; clear 2>/dev/null || true
cat <<'F1'
        /\
       /  \__________________
      /   ●
     |        \    /\
      \        \__/  \__
   ~~~~~\___              
         \  \             
          \  \            
F1
printf '%s\n' "$R" "  > 唤醒青龙之角..." ; tick
printf '%s' "$C"; clear 2>/dev/null || true
cat <<'F2'
        /\                    /\
       /  \__________________/  \
      /   ●                  ●   \
     |        \    /\    /        |
      \        \__/  \__/        /
   ~~~~~\___             ___/~~~~~
         \  \  · 小龙女 ·  /  /
          \  \____________/  /
F2
printf '%s\n' "$R" "  > 展开东方青龙之翼..." ; tick
printf '%s' "$C"; clear 2>/dev/null || true
cat <<'F3'
        /\                    /\
       /  \__________________/  \
      /   ●                  ●   \
     |        \    /\    /        |
      \        \__/  \__/        /
   ~~~~~\___    东方青龙    ___/~~~~~
         \  \  · 小龙女 ·  /  /
          \  \____________/  /
           \    /  \    /   /
            \__/    \__/   /
          ~~~~~~~~~~~~~~~~~~
F3
printf '%s\n' "$R"
for bar in "[          ]" "[##        ]" "[####      ]" "[######    ]" "[########  ]" "[##########]"; do
  printf '%s  小龙女 AI 正在进入独立救援环境  %s\r' "$G" "$bar"; printf '%s' "$R"
  tick
done
printf '\n%s  东方青龙 · 小龙女已就绪，正在检查宿主机根分区...%s\n' "$C" "$R"
sleep 0.5 2>/dev/null || sleep 1
"""

_QINGLONG_UI = r"""#!/bin/sh
# AmikaNG Rescue · 东方青龙终端 UI（纯 ANSI/字符画，不依赖图形环境）
export TERM="${TERM:-linux}"
C=""; G=""; B=""; R=""
if [ -t 1 ] && [ "${TERM:-dumb}" != "dumb" ]; then
  C="$(printf '\033[1;36m')"; G="$(printf '\033[1;33m')"
  B="$(printf '\033[1;34m')"; R="$(printf '\033[0m')"
fi
clear 2>/dev/null || true
printf '%s' "$C"
cat <<'ART'
        /\                    /\
       /  \__________________/  \
      /   ●                  ●   \
     |        \    /\    /        |
      \        \__/  \__/        /
   ~~~~~\___    东方青龙    ___/~~~~~
         \  \  · 小龙女 ·  /  /
          \  \____________/  /
           \    /  \    /   /
            \__/    \__/   /
          ~~~~~~~~~~~~~~~~~~
ART
printf '%s' "$R"
printf '%s╭──────────────────────────────────────────────╮%s\n' "$G" "$R"
printf '%s│%s  %s东方青龙 · 真人感小龙女 AI · AmikaNG Rescue%s  %s│%s\n' "$G" "$R" "$C" "$R" "$G" "$R"
printf '%s│%s  Linux 7.4.0-rc7 独立救援内核 · busybox · 离线 AI   %s│%s\n' "$G" "$R" "$G" "$R"
printf '%s╰──────────────────────────────────────────────╯%s\n' "$G" "$R"
printf '%s  宿主机根：只读挂载到 /mnt/host · 默认不破坏宿主机%s\n' "$B" "$R"
"""

_RESCUE_MENU = r"""#!/bin/sh
# AmikaNG 纯 busybox 应急救援菜单（不依赖 python / 宿主机工具）
ROOT=/mnt/host
if [ -x /opt/amika/qinglong-ui.sh ]; then /opt/amika/qinglong-ui.sh; fi
while true; do
  echo
  echo "==== AmikaNG Rescue 应急菜单（Linux 7.4.0-rc7 · busybox）===="
  echo " 1) 诊断：显示块设备/内核命令行/宿主机根挂载"
  echo " 2) 挂载宿主机根（只读）"
  echo " 3) 文件系统只读检查（fsck -n，不会修复）"
  echo " 4) 查看宿主机 /etc/os-release 与 /etc/fstab"
  echo " 5) 只读收集宿主机日志到 /tmp/amika-logs.tar.gz"
  echo " 6) 备份宿主机数据到 /tmp/amika-host-backup.tar.gz"
  echo " 7) 进入宿主机 chroot shell（人工修复）"
  echo " 8) 应急 shell（挂载点 /mnt/host）"
  echo " 9) 重启 / 0) 关机 / q) 退出菜单"
  echo " 10) 询问 Amika 模型（东方青龙 · 小龙女离线 AI，无需 python）"
  echo " 11) 使用 Amika 多模态模型（看图问答，支持 PNG/BMP/PPM）"
  echo " b) 刷新东方青龙 · 小龙女界面"
  printf "请选择: "; read -r C || C=q
  case "$C" in
    1) echo "--- cmdline"; cat /proc/cmdline; echo "--- blocks"; ls /sys/class/block; echo "--- mount"; mount | grep mnt/host || echo "未挂载" ;;
    2) printf "块设备（如 /dev/sda2 或 UUID=xxx）: "; read -r DEV; mkdir -p "$ROOT"; mount -o ro "$DEV" "$ROOT" && echo "已只读挂载 $DEV -> $ROOT" || echo "挂载失败" ;;
    3) printf "块设备（如 /dev/sda2）: "; read -r DEV; fsck -n "$DEV" || true ;;
    4) cat "$ROOT/etc/os-release" 2>/dev/null; echo "--- fstab"; cat "$ROOT/etc/fstab" 2>/dev/null ;;
    5) mkdir -p /tmp/amika-logs; cp -a "$ROOT/var/log/"* /tmp/amika-logs/ 2>/dev/null; tar czf /tmp/amika-logs.tar.gz -C /tmp amika-logs 2>/dev/null; ls -l /tmp/amika-logs.tar.gz ;;
    6) tar czf /tmp/amika-host-backup.tar.gz --exclude=proc --exclude=sys --exclude=dev --exclude=run --exclude=tmp --exclude=mnt "$ROOT" 2>/dev/null; ls -l /tmp/amika-host-backup.tar.gz ;;
    7) mkdir -p "$ROOT/dev" "$ROOT/proc" "$ROOT/sys"; mount --bind /dev "$ROOT/dev" 2>/dev/null; mount --bind /proc "$ROOT/proc" 2>/dev/null; mount --bind /sys "$ROOT/sys" 2>/dev/null; chroot "$ROOT" /bin/sh || echo "chroot 失败" ;;
    8) /bin/sh ;;
    9) reboot -f ;;
    0) poweroff -f ;;
    10)
      if [ -x /opt/amika/amika-ai-rescue ] && [ -f /opt/amika/amika_lm.bin ]; then
        /opt/amika/amika-ai-rescue --model /opt/amika/amika_lm.bin --tokenizer /opt/amika/amika_tok.bin
      else
        echo "未内置 Amika 自研 AI 模型/推理器"
      fi ;;
    11)
      if [ -x /opt/amika/amika-ai-rescue ] && [ -f /opt/amika/amika_lm.bin ]; then
        printf "请输入宿主机图片路径（PNG/BMP/PPM，如 /mnt/host/home/user/a.png）: "
        read -r IMG
        if [ -n "$IMG" ] && [ -f "$IMG" ]; then
          /opt/amika/amika-ai-rescue --model /opt/amika/amika_lm.bin --tokenizer /opt/amika/amika_tok.bin --image "$IMG"
        else
          echo "图片文件不存在：$IMG"
        fi
      else
        echo "未内置 Amika 多模态模型/推理器"
      fi ;;
    b|B)
      if [ -x /opt/amika/qinglong-ui.sh ]; then /opt/amika/qinglong-ui.sh; fi ;;
    q|Q) exit 0 ;;
    *) echo "无效选项" ;;
  esac
done
"""

_RESCUE_AGENT = r'''#!/usr/bin/env python3
"""AmikaNG 独立救援代理（运行于救援内核 initramfs；纯标准库）。"""
import argparse, json, os, shutil, signal, subprocess, sys, tarfile, time
from pathlib import Path

def run(cmd, timeout=3600, check=False):
    print("[amika]", " ".join(cmd)); sys.stdout.flush()
    try:
        p = subprocess.run(cmd, timeout=timeout)
        if check and p.returncode != 0:
            raise SystemExit(p.returncode)
        return p.returncode
    except Exception as exc:
        print("[amika] 失败:", exc); return 1

def diagnose(root):
    r = Path(root); items = {}
    items["root_exists"] = r.exists()
    items["root_mounted"] = os.path.ismount(r) if r.exists() else False
    for f in ("etc/os-release", "etc/fstab", "boot/grub/grub.cfg", "boot/grub2/grub.cfg", "boot/loader/loader.conf", "var/log"):
        items[f] = (r / f).exists()
    items["disk_usage"] = {}
    try:
        st = os.statvfs(r); items["disk_usage"] = {"free_bytes": st.f_bavail * st.f_frsize, "total_bytes": st.f_blocks * st.f_frsize}
    except Exception: pass
    items["block_devices"] = sorted(p.name for p in Path("/sys/class/block").glob("*"))
    items["recommendations"] = []
    if items["root_exists"] and not items["root_mounted"]:
        items["recommendations"].append("宿主机根未挂载：mount -o ro /dev/sdX2 /mnt/host")
    if not items.get("etc/fstab"):
        items["recommendations"].append("未发现 /etc/fstab，检查是否挂载了正确分区")
    if items.get("boot/grub/grub.cfg") is False and items.get("boot/loader/loader.conf") is False:
        items["recommendations"].append("未发现 GRUB/systemd-boot 配置，可能需要 repair-boot")
    print(json.dumps(items, ensure_ascii=False, indent=2))
    return 0

def collect_logs(root, out):
    out = Path(out or "/tmp/amika-rescue-logs"); out.mkdir(parents=True, exist_ok=True)
    src = Path(root) / "var/log"
    n = 0
    if src.exists():
        for p in sorted(src.rglob("*")):
            if p.is_file() and p.stat().st_size <= 8 * 1024 * 1024:
                dst = out / p.relative_to(src)
                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.exists(): os.link(p, dst)
                except Exception:
                    try: shutil.copy2(p, dst)
                    except Exception: pass
                n += 1
    print(json.dumps({"ok": True, "dir": str(out), "files": n}, ensure_ascii=False)); return 0

def fix_fs(dev, repair=False):
    if not dev: print("需要 --device /dev/sdX2"); return 2
    flags = ["-y"] if repair else ["-n"]
    return run(["fsck"] + flags + [dev])

def backup(root, dest, yes=False):
    root = Path(root)
    if not dest: print("需要 --dest /path/backup.tar.gz"); return 2
    if not root.exists(): print("根目录不存在"); return 2
    if not yes:
        print(json.dumps({"ok": True, "dry_run": True, "root": str(root), "dest": dest, "bytes_estimate": "untested",
                          "note": "加上 --yes 才会创建备份归档"}, ensure_ascii=False)); return 0
    destp = Path(dest); destp.parent.mkdir(parents=True, exist_ok=True)
    skip = {"proc", "sys", "dev", "run", "tmp", "mnt", "media", "lost+found"}
    with tarfile.open(destp, "w:gz") as tf:
        for name in sorted(os.listdir(root)):
            if name in skip or name == destp.name: continue
            tf.add(root / name, arcname=name, recursive=True)
    print(json.dumps({"ok": True, "dest": str(destp), "size": destp.stat().st_size}, ensure_ascii=False)); return 0

def restore(root, archive, yes=False):
    root = Path(root)
    if not archive or not Path(archive).exists(): print("需要存在的 --archive 文件"); return 2
    if not yes:
        print(json.dumps({"ok": True, "dry_run": True, "root": str(root), "archive": archive,
                          "note": "恢复会覆盖文件；请确认后加 --yes（建议先只读挂载检查内容）"}, ensure_ascii=False)); return 0
    with tarfile.open(archive, "r:*") as tf:
        for m in tf.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                print("拒绝不安全的归档路径:", m.name); return 2
        tf.extractall(root)
    print(json.dumps({"ok": True, "restored": archive, "root": str(root)}, ensure_ascii=False)); return 0

def chroot_run(root, cmd, yes=False):
    root = Path(root)
    if not cmd: print("需要 --cmd '命令'"); return 2
    if not yes:
        print(json.dumps({"ok": True, "dry_run": True, "root": str(root), "cmd": cmd,
                          "note": "确认后加 --yes 才会在挂载好 /dev /proc /sys 的 chroot 中执行"}, ensure_ascii=False)); return 0
    for sub, src in (("dev", "/dev"), ("proc", "/proc"), ("sys", "/sys")):
        tgt = root / sub; tgt.mkdir(exist_ok=True)
        if not os.path.ismount(tgt): run(["mount", "--bind", src, str(tgt)])
    try: return run(["chroot", str(root), "/bin/sh", "-c", cmd], timeout=3600)
    finally:
        for sub in ("sys", "proc", "dev"):
            tgt = root / sub
            if os.path.ismount(tgt): run(["umount", "-l", str(tgt)])

def repair_boot(root, yes=False):
    root = Path(root)
    cmd = ("if command -v update-grub >/dev/null 2>&1; then update-grub; "
           "elif command -v grub2-mkconfig >/dev/null 2>&1; then grub2-mkconfig -o /boot/grub2/grub.cfg; "
           "elif command -v bootctl >/dev/null 2>&1; then bootctl install; "
           "else echo '未找到 update-grub/grub2-mkconfig/bootctl'; exit 3; fi")
    return chroot_run(root, cmd, yes=yes)

def repair_packages(root, yes=False):
    cmd = ("if command -v dpkg >/dev/null 2>&1; then dpkg --configure -a && apt-get -f install -y; "
           "elif command -v rpm >/dev/null 2>&1; then rpm --rebuilddb; "
           "elif command -v pacman >/dev/null 2>&1; then pacman --sync --refresh; "
           "else echo '未识别包管理器'; exit 3; fi")
    return chroot_run(root, cmd, yes=yes)

def menu(root):
    print("AmikaNG 独立救援代理（宿主机根: %s）" % root)
    print("  1) diagnose        诊断挂载/引导/磁盘")
    print("  2) fsck --device  只读检查文件系统（--repair 修复）")
    print("  3) collect-logs   收集宿主机日志")
    print("  4) backup/restore 备份或恢复宿主机")
    print("  5) repair-boot    修复 GRUB / systemd-boot（需 --yes）")
    print("  6) repair-packages 修复 dpkg/rpm/pacman（需 --yes）")
    print("  7) chroot --cmd '...' 在宿主机环境执行修复命令（需 --yes）")
    print("  安全说明：本工具只做本机恢复，不提供对外攻击/反攻击能力。")

def main():
    ap = argparse.ArgumentParser(prog="amika-rescue")
    ap.add_argument("--root", default="/mnt/host")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("menu"); sub.add_parser("diagnose")
    p = sub.add_parser("fsck"); p.add_argument("--device"); p.add_argument("--repair", action="store_true")
    p = sub.add_parser("collect-logs"); p.add_argument("--out")
    p = sub.add_parser("backup"); p.add_argument("--dest"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("restore"); p.add_argument("--archive"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("chroot"); p.add_argument("--cmd"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("repair-boot"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("repair-packages"); p.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    if a.cmd in (None, "menu"): menu(a.root); return 0
    if a.cmd == "diagnose": return diagnose(a.root)
    if a.cmd == "fsck": return fix_fs(a.device, a.repair)
    if a.cmd == "collect-logs": return collect_logs(a.root, a.out)
    if a.cmd == "backup": return backup(a.root, a.dest, a.yes)
    if a.cmd == "restore": return restore(a.root, a.archive, a.yes)
    if a.cmd == "chroot": return chroot_run(a.root, a.cmd, a.yes)
    if a.cmd == "repair-boot": return repair_boot(a.root, a.yes)
    if a.cmd == "repair-packages": return repair_packages(a.root, a.yes)
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
'''


def _newc_entry(name: str, data: bytes, mode: int, ino: int, mtime: int) -> bytes:
    name_b = name.encode("utf-8") + b"\x00"
    hdr = ("070701" + "".join(f"{x:08x}" for x in (
        ino, mode, 0, 0, 1, mtime, len(data), 0, 0, 0, 0, len(name_b), 0))).encode("ascii")
    out = hdr + name_b
    out += b"\x00" * ((4 - len(out) % 4) % 4)
    out += data
    out += b"\x00" * ((4 - len(data) % 4) % 4)
    return out


def build_initramfs(config: Optional[dict] = None, output: Optional[str | Path] = None,
                    *, kernel_version: Optional[str] = None, host_root: Optional[str] = None,
                    arch: Optional[str] = None) -> dict:
    """生成独立救援 initramfs（newc cpio + gzip）。不依赖外部工具，不修改宿主机。"""
    ver = str(kernel_version or _cfg(config).get("kernel_version") or RESCUE_KERNEL_VERSION)
    wanted_arch = normalize_rescue_arch(arch or _cfg(config).get("arch") or detect_host().get("rescue_arch"))
    names = asset_names(wanted_arch, ver)
    out = Path(output).expanduser() if output else _state_dir(config) / names["initramfs"]
    if ver != RESCUE_KERNEL_VERSION:
        return {"ok": False, "error": f"仅支持目标救援内核 {RESCUE_KERNEL_VERSION}，收到 {ver}"}
    out.parent.mkdir(parents=True, exist_ok=True)
    mtime = int(time.time())
    bb_path = locate_busybox(config, arch=wanted_arch)
    bb_bytes = b""
    if bb_path is not None:
        try:
            bb_bytes = bb_path.read_bytes()
        except OSError:
            bb_bytes = b""
    entries: list[tuple[str, bytes, int]] = [
        ("dev", b"", 0o040755), ("proc", b"", 0o040755), ("sys", b"", 0o040755),
        ("mnt", b"", 0o040755), ("mnt/host", b"", 0o040755),
        ("opt", b"", 0o040755), ("opt/amika", b"", 0o040755), ("bin", b"", 0o040755),
        ("sbin", b"", 0o040755), ("usr", b"", 0o040755), ("usr/bin", b"", 0o040755),
        ("init", _INIT_SCRIPT.encode("utf-8"), 0o100755),
        ("opt/amika/rescue_agent.py", _RESCUE_AGENT.encode("utf-8"), 0o100755),
        ("opt/amika/rescue_menu.sh", _RESCUE_MENU.encode("utf-8"), 0o100755),
        ("opt/amika/qinglong-ui.sh", _QINGLONG_UI.encode("utf-8"), 0o100755),
        ("opt/amika/qinglong-boot.sh", _QINGLONG_BOOT.encode("utf-8"), 0o100755),
        ("opt/amika/README.txt", (
            "AmikaNG Rescue initramfs for Linux 7.4.0-rc7.\n"
            "Kernel cmdline: amika.root=UUID=<uuid> or amika.root=/dev/sdX2 [amika.fsck=1]\n"
            "The initramfs is read-only by default; destructive repair requires explicit flags.\n"
            "Includes static busybox when amika_ng/assets/busybox-amika is present.\n"
        ).encode("utf-8"), 0o100644),
    ]
    if bb_bytes:
        entries.append(("bin/busybox", bb_bytes, 0o100755))
        entries.append(("bin/sh", b"busybox", 0o120777))
        entry_notes = ["bin/busybox", "bin/sh -> busybox"]
    else:
        entry_notes = ["busybox 未找到：需要外部 /bin/sh 才能启动 init"]
    # 自研 AI 模型内核融合：静态 C 推理器 + 自研模型权重 + 分词器（按架构选择）
    ai_files = [
        ("opt/amika/amika-ai-rescue", _pkg_root() / "assets" / names["ai"], 0o100755),
        ("opt/amika/amika_lm.bin", _pkg_root() / "assets" / "amika_lm.bin", 0o100644),
        ("opt/amika/amika_tok.bin", _pkg_root() / "assets" / "amika_tok.bin", 0o100644),
    ]
    ai_included = 0
    for arc, src, mode in ai_files:
        if src.is_file():
            try:
                entries.append((arc, src.read_bytes(), mode))
                ai_included += 1
            except OSError:
                pass
    if ai_included == len(ai_files):
        entry_notes.append("自研AI:amika-ai-rescue+amika_lm.bin+amika_tok.bin")
    buf = io.BytesIO()
    ino = 1
    for name, data, mode in entries:
        buf.write(_newc_entry(name, data, mode, ino, mtime)); ino += 1
    buf.write(_newc_entry("TRAILER!!!", b"", 0, 0, 0))
    raw_cpio = buf.getvalue()
    gz = gzip.compress(raw_cpio, compresslevel=9)
    out.write_bytes(gz)
    sha = hashlib.sha256(gz).hexdigest()
    return {
        "ok": True, "output": str(out), "bytes": len(gz), "sha256": sha,
        "cpio_bytes": len(raw_cpio), "kernel_version": ver,
        "arch": wanted_arch, "asset_names": names,
        "entries": [e[0] for e in entries] + entry_notes,
        "busybox_included": bool(bb_bytes),
        "ai_included": ai_included == len(ai_files),
        "ai_files_included": ai_included,
        "qinglong_ui_included": True,
        "host_root_default": host_root or "/dev/sda2",
        "cmdline_example": "amika.root=UUID=<host-root-uuid> amika.fsck=1",
        "note": (f"initramfs 已生成（架构 {wanted_arch}，含静态 busybox" +
                 (" + Amika 自研 AI 离线推理模型" if ai_included == len(ai_files) else "") +
                 "，可在内核 boot 后进入应急救援菜单）"
                 if bb_bytes else f"initramfs 已生成（架构 {wanted_arch}），但未找到该架构 busybox；完整启动还需 busybox 与真实内核"),
    }


# ---------------------------------------------------------------------------- 启动项
def grub_snippet(kernel_path: Optional[str] = None, initramfs_path: Optional[str] = None,
                 root_uuid: str = "<HOST-ROOT-UUID>", arch: Optional[str] = None) -> str:
    names = asset_names(arch)
    k = kernel_path or f"/boot/{names['kernel']}"
    i = initramfs_path or f"/boot/{names['initramfs']}"
    return (
        "#!/bin/sh\n"
        "exec tail -n +3 $0\n"
        f"menuentry '{GRUB_TITLE}' --class amika-rescue {{\n"
        f"  linux {k} root=ro amika.root=UUID={root_uuid} amika.fsck=1 ro quiet\n"
        f"  initrd {i}\n"
        "}\n"
    )


def systemd_boot_entry(kernel_path: Optional[str] = None, initramfs_path: Optional[str] = None,
                       root_uuid: str = "<HOST-ROOT-UUID>", arch: Optional[str] = None) -> str:
    names = asset_names(arch)
    k = kernel_path or f"/boot/{names['kernel']}"
    i = initramfs_path or f"/boot/{names['initramfs']}"
    return (f"title   {GRUB_TITLE}\n"
            f"linux   {k}\n"
            f"initrd  {i}\n"
            f"options root=ro amika.root=UUID={root_uuid} amika.fsck=1 ro quiet\n")


def install_boot_entry(config: Optional[dict] = None, *, apply: bool = False,
                       target_dir: Optional[str | Path] = None, root_uuid: str = "<HOST-ROOT-UUID>",
                       kernel_path: Optional[str] = None, initramfs_path: Optional[str] = None) -> dict:
    """生成 / 安装 GRUB 与 systemd-boot 启动项。默认只预览，不修改宿主机引导。"""
    cfg = _cfg(config)
    host = detect_host()
    host_arch = normalize_rescue_arch(cfg.get("arch") or host.get("rescue_arch"))
    names = asset_names(host_arch)
    kp = kernel_path or cfg.get("kernel_path") or f"/boot/{names['kernel']}"
    ip = initramfs_path or cfg.get("initramfs_path") or f"/boot/{names['initramfs']}"
    grub = grub_snippet(kp, ip, root_uuid, arch=host_arch)
    sdb = systemd_boot_entry(kp, ip, root_uuid, arch=host_arch)
    result: dict[str, Any] = {
        "ok": True, "apply": bool(apply), "kernel_path": kp, "initramfs_path": ip,
        "root_uuid": root_uuid, "grub_snippet": grub, "systemd_boot_entry": sdb,
        "files_written": [],
    }
    if not apply:
        result["note"] = "预览模式（默认）：加 --apply 才会写入引导配置；请确认已备份 /boot 与引导分区"
        return result
    if not host["is_linux"]:
        result.update({"ok": False, "note": "仅在 Linux 宿主机上可写入 GRUB/systemd-boot；Windows 请使用预览片段"})
        return result
    if target_dir:
        base = Path(target_dir).expanduser()
    else:
        base = Path("/boot") if host["boot_mode"] == "uefi" else Path("/boot")
    try:
        base.mkdir(parents=True, exist_ok=True)
        gdir = base / "grub.d"; gdir.mkdir(exist_ok=True)
        gp = gdir / "40_amika_rescue"
        gp.write_text(grub, encoding="utf-8"); gp.chmod(0o755)
        sdir = base / "loader" / "entries"; sdir.mkdir(parents=True, exist_ok=True)
        sp = sdir / "amika-rescue.conf"
        sp.write_text(sdb, encoding="utf-8")
        result["files_written"] = [str(gp), str(sp)]
        if not target_dir:
            rc1, o1, e1 = _sh(["update-grub"], 60)
            if rc1 != 0:
                rc1, o1, e1 = _sh(["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"], 60)
            result["grub_update"] = {"rc": rc1, "out": o1[-500:], "err": e1[-500:]}
        result["note"] = "启动项已写入；重启前请检查 /boot 中内核与 initramfs 文件是否存在"
    except Exception as exc:
        result.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return result


def build_kernel_script(output: Optional[str | Path] = None) -> dict:
    """输出 Linux 7.4.0-rc7 救援内核构建脚本（在 Linux 构建机运行）。"""
    script = r'''#!/bin/sh
# AmikaNG Rescue kernel builder — Linux 7.4.0-rc7 (run on a Linux build host)
# Usage: sudo ./build_rescue_kernel.sh [--arch x86_64|arm64] [--jobs N] [--sha256 <tarball sha256>]
set -eu
VERSION="7.4.0-rc7"
ARCH="$(uname -m)"; JOBS="$(nproc 2>/dev/null || echo 4)"; WANT_SHA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCH="$2"; shift 2;;
    --jobs) JOBS="$2"; shift 2;;
    --sha256) WANT_SHA="$2"; shift 2;;
    *) echo "unknown arg: $1" >&2; exit 2;;
  esac
done
case "$ARCH" in
  x86_64|amd64) ARCH="x86_64"; KARCH="x86"; IMG="arch/x86/boot/bzImage"; SUFFIX=""; CROSS="";;
  arm64|aarch64) ARCH="arm64"; KARCH="arm64"; IMG="arch/arm64/boot/Image"; SUFFIX="-arm64"; CROSS="${CROSS_COMPILE:-aarch64-linux-gnu-}";;
  armv7|armhf|arm) ARCH="armv7"; KARCH="arm"; IMG="arch/arm/boot/zImage"; SUFFIX="-armv7"; CROSS="${CROSS_COMPILE:-arm-linux-gnueabihf-}";;
  *) echo "unsupported arch: $ARCH" >&2; exit 2;;
esac
WORK="$(pwd)/amika-rescue-build-$VERSION"; mkdir -p "$WORK"; cd "$WORK"
TAR="linux-$VERSION.tar.xz"
URL="https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/snapshot/$TAR"
if ! curl -fL --retry 3 -o "$WORK/$TAR" "$URL"; then
  echo "[amika] snapshot URL failed; trying CDN"; curl -fL --retry 3 -o "$WORK/$TAR" "https://cdn.kernel.org/pub/linux/kernel/v7.x/$TAR"
fi
if [ ! -f "$TAR" ]; then
  echo "[amika] 下载 $URL"
  curl -fL --retry 3 -o "$TAR" "$URL"
  curl -fL --retry 3 -o "$TAR.sign" "$URL.sign" || true
fi
if [ -n "$WANT_SHA" ]; then
  echo "$WANT_SHA  $TAR" | sha256sum -c -
else
  echo "[amika] 未指定 --sha256；请自行核对 kernel.org 公布的校验值/签名"
fi
if [ -f "$TAR.sign" ] && command -v gpg >/dev/null 2>&1; then
  gpg --verify "$TAR.sign" "$TAR" || echo "[amika] 警告：GPG 校验未通过或缺少公钥，停止构建前请人工确认" 
fi
[ -d "linux-$VERSION" ] || tar -xf "$TAR"
cd "linux-$VERSION"
# 基于 tinyconfig 叠加救援必需驱动；localmodconfig 依赖宿主模块，不用于跨机救援内核
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" tinyconfig
CFG=".config"
enable() { key="$1"; val="${2:-y}"; if grep -q "^$key=" "$CFG"; then sed -i "s|^$key=.*|$key=$val|" "$CFG"; elif grep -q "^# $key is not set" "$CFG"; then sed -i "s|^# $key is not set|$key=$val|" "$CFG"; else echo "$key=$val" >> "$CFG"; fi; }
for k in CONFIG_BLK_DEV_INITRD CONFIG_RD_GZIP CONFIG_DEVTMPFS CONFIG_DEVTMPFS_MOUNT CONFIG_TMPFS \
         CONFIG_PROC_FS CONFIG_SYSFS CONFIG_BINFMT_ELF CONFIG_EXT4_FS CONFIG_VFAT_FS CONFIG_BLK_DEV_SD \
         CONFIG_ATA CONFIG_EFI_PARTITION CONFIG_PRINTK CONFIG_TTY CONFIG_SMP CONFIG_PCI \
         CONFIG_BLOCK CONFIG_MULTIUSER CONFIG_NET CONFIG_UNIX CONFIG_CMDLINE; do enable "$k" y; done
if [ "$ARCH" = "x86_64" ]; then enable CONFIG_64BIT y; enable CONFIG_SERIAL_8250_CONSOLE y; fi
if [ "$ARCH" = "arm64" ] || [ "$ARCH" = "armv7" ]; then
  for k in CONFIG_SERIAL_AMBA_PL011 CONFIG_SERIAL_AMBA_PL011_CONSOLE CONFIG_ARM_AMBA CONFIG_ARM_GIC \
           CONFIG_VIRTIO_MMIO CONFIG_VIRTIO_BLK CONFIG_VIRTIO_CONSOLE CONFIG_ARM64 CONFIG_EFI CONFIG_FB_EFI; do enable "$k" y; done
fi
for k in CONFIG_SQUASHFS CONFIG_OVERLAY_FS CONFIG_VIRTIO_BLK CONFIG_VIRTIO_PCI CONFIG_NVME_CORE CONFIG_NVME_BLOCK \
         CONFIG_E1000 CONFIG_E1000E CONFIG_R8169 CONFIG_USB_STORAGE CONFIG_FB_EFI CONFIG_FB_SIMPLE CONFIG_KALLSYMS \
         CONFIG_SERIAL_8250_CONSOLE CONFIG_SERIAL_8250; do enable "$k" y; done
enable CONFIG_BINFMT_SCRIPT y
enable CONFIG_LOCALVERSION "-qinglong" 2>/dev/null || true
sed -i 's/^CONFIG_LOCALVERSION=.*/CONFIG_LOCALVERSION="-qinglong"/' "$CFG"
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" olddefconfig
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" -j"$JOBS"
OUT="../amika-rescue-out"; mkdir -p "$OUT"
cp "$IMG" "$OUT/vmlinuz-$VERSION-qinglong$SUFFIX"
cp "$CFG" "$OUT/config-$VERSION-qinglong$SUFFIX"
cat > "$OUT/README.txt" <<EOF
AmikaNG Qinglong（青龙）Rescue kernel: Linux $VERSION ($ARCH)
vmlinuz: vmlinuz-$VERSION-qinglong$SUFFIX
config:  config-$VERSION-qinglong$SUFFIX
下一步：运行 amika-ng rescue build-initramfs --arch $ARCH --output '$OUT/initramfs-$VERSION-qinglong$SUFFIX.img'
并在目标机上用 amika-ng rescue install-boot --apply --root-uuid <UUID> 安装启动项
EOF
echo "[amika] 完成：$OUT/vmlinuz-$VERSION-qinglong$SUFFIX"
'''
    if output:
        p = Path(output).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(script, encoding="utf-8")
        try:
            p.chmod(0o755)
        except OSError:
            pass
        return {"ok": True, "path": str(p), "bytes": len(script.encode("utf-8")),
                "kernel_version": RESCUE_KERNEL_VERSION, "note": "在 Linux 构建机上运行；本机不会伪造内核产物"}
    return {"ok": True, "script": script, "kernel_version": RESCUE_KERNEL_VERSION,
            "note": "传入 output 可写为 .sh 文件；仅在 Linux 构建机可编译内核"}


def rescue_plan() -> dict:
    """宿主机崩溃时的独立救援流程（声明式，不执行）。"""
    return {
        "ok": True,
        "kernel_version": RESCUE_KERNEL_VERSION,
        "boot_strategy": [
            "在独立分区/ESP 安装 AmikaNG 救援启动项（GRUB 或 systemd-boot），与宿主机系统分开",
            "构建 Linux 7.4.0-rc7 最小救援内核（脚本已提供，需在 Linux 构建机执行并核对签名）",
            "生成并放入 initramfs-7.4.0-rc7-amika.img 与 vmlinuz-7.4.0-rc7-amika",
            "启动时选择 AmikaNG Rescue；默认只读挂载宿主机，人工确认后才修复",
        ],
        "recovery_actions": [
            {"name": "diagnose", "desc": "检查宿主机根挂载、/etc/fstab、GRUB/systemd-boot、磁盘空间"},
            {"name": "fsck", "desc": "先只读 fsck -n；确认后加 --repair 修复文件系统"},
            {"name": "collect-logs", "desc": "只读收集 /var/log 到救援介质"},
            {"name": "backup", "desc": "把宿主机数据备份为 tar.gz（需 --yes）"},
            {"name": "restore", "desc": "从备份恢复（需 --yes，且先做路径安全检查）"},
            {"name": "repair-boot", "desc": "在 chroot 内 update-grub / grub2-mkconfig / bootctl"},
            {"name": "repair-packages", "desc": "在 chroot 内修复 dpkg/rpm/pacman 数据库与损坏包"},
            {"name": "chroot", "desc": "在宿主机环境执行自定义修复命令（需 --yes）"},
        ],
        "isolation_limits": "这是独立启动的救援系统，不是在内核崩溃时仍运行在同一宿主机内的进程；需要单独引导分区与重启。",
        "security_boundary": "defensive-recovery-only; 无对外攻击/反攻击功能",
    }


def rescue_status(config: Optional[dict] = None) -> dict:
    host = detect_host()
    host_arch = normalize_rescue_arch(_cfg(config).get("arch") or host.get("rescue_arch"))
    names = asset_names(host_arch)
    kernel = locate_kernel(config, arch=host_arch)
    state = _state_dir(config)
    ram_candidates = [state / names["initramfs"],
                      _pkg_root() / "assets" / names["initramfs"]]
    ram = next((p for p in ram_candidates if p.exists()), ram_candidates[0])
    boot_candidates = [Path("/boot") / names["kernel"], Path("/boot") / names["initramfs"]]
    bb = locate_busybox(config, arch=host_arch)
    assets = _pkg_root() / "assets"
    ai_bin = assets / names["ai"]
    ai_model = assets / "amika_lm.bin"
    ai_tok = assets / "amika_tok.bin"
    ai_ok = bool(ai_bin.is_file() and ai_model.is_file() and ai_tok.is_file())
    ready = bool(kernel.get("ok") and ram.exists() and bb is not None)
    return {
        "ok": True, "kernel_version": RESCUE_KERNEL_VERSION, "host": host, "arch": host_arch,
        "supported_arches": list(SUPPORTED_RESCUE_ARCHES), "asset_names": names,
        "kernel": kernel,
        "busybox": {"path": str(bb) if bb else None, "exists": bb is not None},
        "ai_fusion": {
            "ready": ai_ok, "runtime": str(ai_bin), "model": str(ai_model), "tokenizer": str(ai_tok),
            "model_bytes": ai_model.stat().st_size if ai_model.exists() else 0,
            "note": ("自研 AI 模型内核已融合：静态 C 推理器 + 自研权重 + BPE 分词器，内置于 initramfs，可离线运行"
                     if ai_ok else "尚未融合自研 AI（缺少 amika-ai-rescue/amika_lm.bin/amika_tok.bin）"),
        },
        "initramfs": {"path": str(ram), "exists": ram.exists(), "bytes": ram.stat().st_size if ram.exists() else 0},
        "installed_boot_files": {str(p): p.exists() for p in boot_candidates},
        "ready": ready,
        "note": (f"独立救援环境已就绪（架构 {host_arch}，真实 7.4.0-rc7 内核 + 含 busybox 的 initramfs）" if ready else
                 f"架构 {host_arch} 尚未完整就绪：需要该架构的真实 Linux 7.4.0-rc7 内核镜像、busybox 与 initramfs（可运行 rescue build-initramfs）"),
    }


def format_rescue_status(st: dict) -> str:
    h = st.get("host") or {}
    k = st.get("kernel") or {}
    lines = [
        "【AmikaNG 独立救援环境（目标内核 Linux %s）】" % st.get("kernel_version"),
        f"  宿主机：{h.get('os')} {h.get('arch')} · 救援资源架构 {st.get('arch') or h.get('rescue_arch')} · 当前内核 {h.get('kernel')} · 引导 {h.get('boot_mode')}",
        f"  支持架构：{', '.join(st.get('supported_arches') or SUPPORTED_RESCUE_ARCHES)}",
        f"  救援内核：{'已校验 ' + str(k.get('version')) if k.get('ok') else '未就绪（' + str(k.get('note') or k.get('error') or '') + '）'}",
    ]
    if k.get("image"):
        lines.append(f"  内核镜像：{k.get('image')}")
    if k.get("required_missing"):
        lines.append("  缺少必要配置：" + ", ".join(k["required_missing"][:8]))
    im = st.get("initramfs") or {}
    bb = st.get("busybox") or {}
    lines.append(f"  救援 initramfs：{'已生成 ' + im.get('path', '') if im.get('exists') else '未生成'}")
    lines.append(f"  内置 busybox：{'有（' + str(bb.get('path')) + '）' if bb.get('exists') else '无'}")
    af = st.get("ai_fusion") or {}
    lines.append("  自研 AI 模型内核：" + ("已融合（静态 C 推理器 + 自研权重，离线可用）" if af.get("ready") else "未融合"))
    lines.append("  就绪：" + ("是" if st.get("ready") else "否") + " — " + str(st.get("note", "")))
    return "\n".join(lines)