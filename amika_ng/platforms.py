"""跨平台支持模块（0.20.0）：Linux 全发行版 / macOS（Intel+Apple Silicon）/ iOS / Android(Termux) / ARM 识别与能力矩阵。

设计原则：核心（CLI、大脑网关、Agent 工具、内容生成、商业、技能、存储、附件、自研模型/科研）全部
纯 Python 标准库，不依赖任何架构相关二进制，因此同一份纯 Python 轮子可在 x86_64 / aarch64 / armv7 /
riscv64 等架构与 Windows / macOS / Linux / iOS / Android(Termux) 上直接运行；可选的本机大模型推理与
3D 桌宠窗口按平台能力降级。

提供：
  * detect_platform()       —— 识别 OS（windows/macos/ios/linux/android）、发行版（/etc/os-release）、
                              架构（x86_64/arm64/armv7/riscv64...）、包管理器、是否 Termux。
  * platform_matrix()       —— 各平台/架构能力覆盖矩阵（full / tk / web / cli / none）。
  * install_guide()         —— 按当前平台与发行版给出安装命令与包格式。
  * format_platform / format_matrix / format_guide —— 文本输出。
  * platform_tag()          —— 产物命名用标签（如 linux-x86_64、macos-arm64、ios-arm64）。
"""
from __future__ import annotations

import os
import platform as _pyplatform
import shutil
import sys
from pathlib import Path
from typing import Optional

OS_LABELS = {
    "windows": "Windows",
    "macos": "macOS（苹果系统）",
    "ios": "iOS（iPhone / iPad）",
    "linux": "Linux",
    "android": "Android（Termux 终端环境）",
    "other": "其它系统",
}

ARCH_LABELS = {
    "x86_64": "x86_64（64 位 Intel/AMD）",
    "x86": "x86（32 位）",
    "arm64": "ARM64 / aarch64（64 位 ARM）",
    "armv7": "ARMv7（32 位 ARM）",
    "riscv64": "RISC-V 64",
    "ppc64le": "PowerPC 64 LE",
    "loongarch64": "龙芯 LoongArch 64",
    "s390x": "s390x",
    "unknown": "未知架构",
}

# 各发行版 → 包管理器 / 原生包格式 / 安装命令
_DISTRO_PKG = {
    "debian": ("apt", "deb", "sudo apt install -y {pkg}"),
    "ubuntu": ("apt", "deb", "sudo apt install -y {pkg}"),
    "linuxmint": ("apt", "deb", "sudo apt install -y {pkg}"),
    "kali": ("apt", "deb", "sudo apt install -y {pkg}"),
    "raspbian": ("apt", "deb", "sudo apt install -y {pkg}"),
    "fedora": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "rhel": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "centos": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "rocky": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "almalinux": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "ol": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "arch": ("pacman", "pkg.tar.zst", "sudo pacman -S --noconfirm {pkg}"),
    "manjaro": ("pacman", "pkg.tar.zst", "sudo pacman -S --noconfirm {pkg}"),
    "endeavouros": ("pacman", "pkg.tar.zst", "sudo pacman -S --noconfirm {pkg}"),
    "opensuse": ("zypper", "rpm", "sudo zypper --non-interactive install {pkg}"),
    "opensuse-leap": ("zypper", "rpm", "sudo zypper --non-interactive install {pkg}"),
    "opensuse-tumbleweed": ("zypper", "rpm", "sudo zypper --non-interactive install {pkg}"),
    "sles": ("zypper", "rpm", "sudo zypper --non-interactive install {pkg}"),
    "alpine": ("apk", "apk", "sudo apk add {pkg}"),
    "gentoo": ("emerge", "ebuild", "sudo emerge {pkg}"),
    "void": ("xbps", "xbps", "sudo xbps-install -y {pkg}"),
    "nixos": ("nix", "nix", "nix-env -iA nixpkgs.{pkg}"),
    "solus": ("eopkg", "eopkg", "sudo eopkg install -y {pkg}"),
    "amzn": ("dnf", "rpm", "sudo dnf install -y {pkg}"),
    "android": ("pkg", "termux", "pkg install -y {pkg}"),
}


def normalize_arch(machine: Optional[str] = None) -> dict:
    """把 platform.machine() / uname -m 归一化为统一架构名。"""
    raw = str(machine or _pyplatform.machine() or "").strip().lower()
    m = raw
    if m in ("x86_64", "amd64", "x64", "em64t"):
        key = "x86_64"
    elif m in ("aarch64", "arm64", "aarch64_be", "armv8b", "armv8l") or m.startswith(("iphone", "ipad", "ipod")):
        key = "arm64"
    elif m.startswith("armv7") or m.startswith("armv6") or m in ("arm", "armhf", "armv8l"):
        key = "armv7"
    elif m in ("i386", "i686", "x86", "ia32"):
        key = "x86"
    elif m.startswith("riscv64"):
        key = "riscv64"
    elif m.startswith("ppc64"):
        key = "ppc64le" if "le" in m else "ppc64"
    elif m.startswith("loongarch64") or m == "loong64":
        key = "loongarch64"
    elif m.startswith("s390x"):
        key = "s390x"
    else:
        key = "unknown"
    bits = 64 if key in ("x86_64", "arm64", "riscv64", "ppc64le", "ppc64", "loongarch64", "s390x") else (32 if key in ("x86", "armv7") else 0)
    return {"raw": raw or "unknown", "arch": key, "bits": bits, "label": ARCH_LABELS.get(key, raw or "未知架构"),
            "is_arm": key in ("arm64", "armv7"), "is_x86": key in ("x86_64", "x86")}


def parse_os_release(text: str) -> dict:
    """解析 /etc/os-release 内容为字典（去掉引号，忽略注释）。"""
    out: dict = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


def _read_os_release() -> dict:
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        try:
            if os.path.isfile(p):
                return parse_os_release(Path(p).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
    return {}


def _is_termux(env: Optional[dict] = None, plat: Optional[str] = None) -> bool:
    env = os.environ if env is None else env
    prefix = str(env.get("PREFIX") or "")
    return bool(env.get("TERMUX_VERSION")) or "com.termux" in prefix or (plat == "android" and "termux" in str(env.get("SHELL") or "").lower())


def _is_android(env: Optional[dict] = None, sys_platform: Optional[str] = None) -> bool:
    env = os.environ if env is None else env
    sp = sys_platform or sys.platform
    if sp == "android" or sp.startswith("linux-android"):
        return True
    if _is_termux(env):
        return True
    # 非 Termux 的 Android Python（如 Chaquopy/Kivy）：存在 Android 特征环境变量且不是完整桌面 Linux
    return bool(env.get("ANDROID_ROOT") and env.get("ANDROID_DATA") and not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"))


def _is_ios(env: Optional[dict] = None, sys_platform: Optional[str] = None) -> bool:
    """识别 iOS / iPadOS：原生 Python（iOS 平台轮子/a-Shell/Pythonista）或显式 AMIKA_IOS=1。"""
    env = os.environ if env is None else env
    sp = str(sys_platform if sys_platform is not None else sys.platform)
    if sp == "ios" or sp.startswith("ios-"):
        return True
    if str(env.get("AMIKA_IOS") or "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    # 某些 iOS Python 环境把 sys.platform 报成 darwin，但带有 iOS 专属环境变量
    if env.get("SIMULATOR_UDID") or env.get("IPHONEOS_DEPLOYMENT_TARGET"):
        return True
    # a-Shell / Pythonista 特征（Home 位于 iOS App 容器内）
    home = str(env.get("HOME") or "")
    if ("/Containers/Data/Application/" in home or "/Containers/Shared/AppGroup/" in home) and sp == "darwin":
        return True
    return False


def detect_linux_distro(os_release: Optional[dict] = None) -> dict:
    """识别 Linux 发行版 / 包管理器 / 可安装的原生包格式。"""
    data = os_release if os_release is not None else _read_os_release()
    did = str(data.get("ID") or "").strip().lower()
    id_like = [x.strip().lower() for x in str(data.get("ID_LIKE") or "").split() if x.strip()]
    candidates = [did] + id_like
    key = next((c for c in candidates if c in _DISTRO_PKG), None)
    pm, fmt, cmd = _DISTRO_PKG.get(key, ("unknown", "tar.gz", ""))
    # 安装器可用性以实际 PATH 为准（可能未装 sudo 等）
    if pm != "unknown" and not shutil.which(pm):
        usable = False
    else:
        usable = pm != "unknown"
    name = str(data.get("PRETTY_NAME") or data.get("NAME") or (did.title() if did else "Linux"))
    return {
        "id": did or "linux",
        "name": name,
        "version": str(data.get("VERSION_ID") or data.get("VERSION") or ""),
        "family": key or did or "linux",
        "id_like": id_like,
        "package_manager": pm,
        "install_cmd": cmd,
        "package_format": fmt,
        "manager_available": usable,
        "is_debian": key in ("debian", "ubuntu", "linuxmint", "kali", "raspbian"),
        "is_rpm": fmt == "rpm",
        "is_arch": pm == "pacman",
        "is_alpine": pm == "apk",
    }


def detect_platform(env: Optional[dict] = None, machine: Optional[str] = None,
                    sys_platform: Optional[str] = None, os_release: Optional[dict] = None) -> dict:
    """综合识别当前平台（参数可注入，便于测试跨平台分支）。"""
    env = os.environ if env is None else env
    sp = sys_platform if sys_platform is not None else sys.platform
    arch = normalize_arch(machine)
    if sp.startswith("win"):
        os_key = "windows"
    elif _is_ios(env, sp):
        os_key = "ios"
    elif sp == "darwin":
        os_key = "macos"
    elif _is_android(env, sp):
        os_key = "android"
    elif sp.startswith("linux"):
        os_key = "linux"
    else:
        os_key = "other"
    termux = _is_termux(env, os_key)
    distro = detect_linux_distro(os_release if os_release is not None else ({} if os_key != "linux" else None))
    if os_key == "android":
        distro = dict(distro, id="android" if not termux else "termux", name="Android / Termux" if termux else "Android",
                      family="android", package_manager="pkg" if termux else "unknown",
                      install_cmd="pkg install -y {pkg}" if termux else "", package_format="termux",
                      manager_available=bool(shutil.which("pkg")) if termux else False,
                      is_debian=False, is_rpm=False, is_arch=False, is_alpine=False)
    elif os_key == "ios":
        distro = {"id": "ios", "name": "iOS / iPadOS", "version": str(env.get("AMIKA_IOS_VERSION") or ""),
                  "family": "ios", "id_like": [], "package_manager": "unknown", "install_cmd": "",
                  "package_format": "ipa", "manager_available": False,
                  "is_debian": False, "is_rpm": False, "is_arch": False, "is_alpine": False}
    elif os_key == "macos":
        distro = {"id": "macos", "name": "macOS", "version": str(_pyplatform.mac_ver()[0] or ""), "family": "macos",
                  "id_like": [], "package_manager": "brew" if shutil.which("brew") else "unknown",
                  "install_cmd": "brew install {pkg}", "package_format": "pkg" if shutil.which("pkgbuild") else "app",
                  "manager_available": bool(shutil.which("brew")), "is_debian": False, "is_rpm": False,
                  "is_arch": False, "is_alpine": False}
    elif os_key in ("windows", "other"):
        distro = {"id": os_key, "name": OS_LABELS.get(os_key, os_key), "version": "", "family": os_key, "id_like": [],
                  "package_manager": "winget" if (os_key == "windows" and shutil.which("winget")) else "unknown",
                  "install_cmd": "winget install --id {pkg}" if os_key == "windows" else "",
                  "package_format": "exe" if os_key == "windows" else "unknown",
                  "manager_available": bool(shutil.which("winget")) if os_key == "windows" else False,
                  "is_debian": False, "is_rpm": False, "is_arch": False, "is_alpine": False}
    has_display = (bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")) or sp.startswith("win") or sp == "darwin"
                   or (os_key in ("ios", "android") and not env.get("SSH_CONNECTION")))
    try:
        import tkinter  # noqa: F401
        has_tk = os_key not in ("ios", "android") and True
    except Exception:
        has_tk = False
    return {
        "os": os_key,
        "os_label": OS_LABELS.get(os_key, os_key),
        "is_ios": os_key == "ios",
        "is_mobile": os_key in ("ios", "android"),
        "arch": arch["arch"],
        "arch_label": arch["label"],
        "machine": arch["raw"],
        "bits": arch["bits"],
        "is_arm": arch["is_arm"],
        "is_x86": arch["is_x86"],
        "termux": termux,
        "distro": distro,
        "distro_id": distro.get("id") or os_key,
        "distro_name": distro.get("name") or OS_LABELS.get(os_key, os_key),
        "package_manager": distro.get("package_manager") or "unknown",
        "package_format": distro.get("package_format") or "unknown",
        "has_display": has_display,
        "has_tk": has_tk,
        "python": _pyplatform.python_version(),
        "python_impl": _pyplatform.python_implementation(),
    }


def platform_tag(p: Optional[dict] = None) -> str:
    p = p or detect_platform()
    return f"{p['os']}-{p['arch']}"


# ---------------------------------------------------------------------------- 能力矩阵
# status: full = 完整原生；tk = 可选 Tkinter 窗口；web = 浏览器/PWA（可添加到主屏幕）；cli = 终端模式；none = 不支持
FEATURES = [
    ("core", "AI 核心 / CLI / 网关 / Agent 工具", "full", "full", "full", "full", "cli",
     "纯 Python 标准库；同一份 py3-none-any 轮子全平台全架构可用；iOS 可在 a-Shell / Pythonista 中运行"),
    ("localapps", "本机软件探测 / 启动 / 安装", "full", "full", "full", "cli", "none",
     "Linux 读 .desktop + PATH，用 apt/dnf/pacman/zypper/apk 安装；macOS 读 .app + brew；Android 用 Termux 的 pkg；iOS 沙盒不允许拉起其它 App"),
    ("maker", "自研内容生成（DOCX/XLSX/PPTX/PDF/SVG/MD/HTML）", "full", "full", "full", "full", "cli",
     "纯标准库直写 OOXML；PDF 可选 reportlab；iOS 生成后可在「文件」App 中打开/分享"),
    ("business", "商业测算 / 计划书 / 经营台账", "full", "full", "full", "full", "cli", "纯标准库 + SQLite"),
    ("plugin_hub", "DSH 技能市场镜像 / 技能吸收", "full", "full", "full", "full", "cli", "纯标准库 HTTP + 本地缓存"),
    ("storage", "磁盘探测 / 空间不足自动换盘", "full", "full", "full", "full", "cli",
     "POSIX 读 /proc/mounts、/Volumes、/storage/emulated/0；iOS 使用 App 沙盒可写目录"),
    ("npu", "全厂商 NPU 统一支持（含手机 NPU / 自研 INT8 微内核）", "full", "full", "full", "full", "cli",
     "自研 npu.py：探测 Intel/AMD/Qualcomm/Apple/海思/联发科/三星/谷歌/展锐/Rockchip 等 21 家；iOS 探测 Apple ANE + Core ML 规划，非原生宿主自动回退 purepy INT8"),
    ("attachments", "文件上传 / 附件库 / 正文提取", "full", "full", "full", "full", "cli",
     "零依赖解析图片与文本；PDF/Office 可选装解析库；iOS 可通过 Safari 文件/相册选择上传到 Web/PWA"),
    ("selfmodel", "自研微型 Transformer / 自进化", "full", "full", "full", "full", "cli", "纯 Python + 可选 NumPy；ARM 原生执行"),
    ("research", "独立学术 / 科研", "full", "full", "full", "full", "cli", "纯 Python 统计与绘图"),
    ("gateway", "OpenAI/Ollama 兼容网关", "full", "full", "full", "full", "cli", "Python 标准库 HTTP 服务器，可被局域网/本机调用"),
    ("local_llm", "自研 NumPy 主核本地推理", "full", "full", "full", "none", "none",
     "依赖各平台/架构的 llama.cpp 运行时；没有对应二进制时自动用远端 API（不阻塞核心功能）"),
    ("desktop_pet", "3D 龙女桌宠窗口", "full", "none", "none", "none", "none", "Win32/OpenGL 原生窗口；其他系统用终端、Tk 或移动端 Web/PWA"),
    ("tray", "系统托盘 / 字幕窗", "full", "none", "cli", "cli", "none", "字幕窗为 Win32 原生；Linux/macOS/Android 走终端输出"),
    ("gui", "图形对话窗口 / 手机 PWA", "full", "tk", "tk", "cli", "web",
     "Windows 原生 3D 桌宠；macOS/Linux 检测到 Tkinter 时启动跨平台桌面窗口；iOS 用 Safari 打开 `amika-ng web` 并「添加到主屏幕」成 PWA"),
    ("offline_asr", "离线语音识别 / 实时同传", "full", "cli", "cli", "none", "none",
     "需要 whisper.cpp / Piper 对应平台的二进制与模型"),
]

_STATUS_LABEL = {"full": "✔ 完整", "tk": "✔ Tk 窗口", "web": "✔ Web/PWA", "cli": "✔ 终端", "none": "—"}


def platform_matrix(p: Optional[dict] = None) -> list[dict]:
    """能力矩阵：每项能力的 windows/macos/linux/android/ios 状态 + ARM 说明。"""
    p = p or detect_platform()
    rows = []
    for key, name, win, mac, lin, andr, ios, note in FEATURES:
        arm = "✔" if key not in ("desktop_pet", "tray") else ("Windows ARM 依 Win32 兼容" if key == "desktop_pet" else "仅 Windows")
        if key == "local_llm":
            arm = "视 arch 的 llama.cpp 轮子"
        rows.append({"key": key, "name": name, "windows": win, "macos": mac, "linux": lin, "android": andr,
                     "ios": ios, "arm": arm, "note": note})
    return rows


def supports(feature: str, p: Optional[dict] = None) -> bool:
    p = p or detect_platform()
    row = next((r for r in platform_matrix(p) if r["key"] == feature), None)
    if not row:
        return False
    return row.get(p["os"], "none") != "none"


def format_platform(p: Optional[dict] = None) -> str:
    p = p or detect_platform()
    d = p["distro"]
    lines = [
        f"AmikaNG 跨平台信息",
        f"  操作系统：{p['os_label']}（{p['os']}）",
        f"  发行版/版本：{p['distro_name']} {d.get('version') or ''}".rstrip(),
        f"  处理器架构：{p['arch_label']}（原始：{p['machine']}，{p['bits']} 位）",
        f"  ARM 平台：{'是' if p['is_arm'] else '否'}",
        f"  包管理器：{p['package_manager']}（可用：{'是' if d.get('manager_available') else '否'}）  原生包格式：{p['package_format']}",
        f"  Termux：{'是' if p['termux'] else '否'}  ·  图形显示：{'有' if p['has_display'] else '无（终端模式）'}  ·  Tkinter：{'可用' if p['has_tk'] else '不可用'}",
        f"  Python：{p['python']}（{p['python_impl']}）  ·  产物标签：{platform_tag(p)}",
    ]
    return "\n".join(lines)


def format_matrix(rows: Optional[list] = None) -> str:
    rows = rows or platform_matrix()
    lines = ["AmikaNG 平台/架构能力矩阵（✔=支持，—=不支持）："]
    head = f"  {'能力':<32}{'Windows':<11}{'macOS':<11}{'Linux':<11}{'Android':<11}{'iOS':<11}{'ARM'}"
    lines.append(head)
    for r in rows:
        cells = [_STATUS_LABEL.get(r[k], r[k]) for k in ("windows", "macos", "linux", "android", "ios")]
        lines.append(f"  {r['name'][:16]:<32}{cells[0]:<11}{cells[1]:<11}{cells[2]:<11}{cells[3]:<11}{cells[4]:<11}{r['arm'][:14]}")
    lines.append("  说明：同一份纯 Python 轮子（py3-none-any）可在全部操作系统/架构上安装；iOS 支持 Safari Web/PWA（添加到主屏幕）+ a-Shell 本机 Python + 可选的 Xcode 原生打包，详见 `amika-ng platform guide`。")
    return "\n".join(lines)


def install_guide(p: Optional[dict] = None) -> str:
    """按当前平台/发行版给出安装方式（也包含其它平台的通用安装方法）。"""
    p = p or detect_platform()
    ver = "0.20.0"
    did = p.get("distro_id") or ""
    pm = p.get("package_manager") or "unknown"
    pkgs = []
    if p["os"] == "linux":
        pkgs.append(f"【{p['distro_name']} · {p['arch']}】")
        if did in ("debian", "ubuntu", "linuxmint", "kali", "raspbian"):
            pkgs += [f"  sudo apt install -y python3 python3-pip",
                     f"  sudo dpkg -i AmikaNG-{ver}-linux-amd64.deb （ARM 为 arm64/armhf 版）",
                     f"  # 或免 root 通用方式：", f"  tar xzf AmikaNG-{ver}-universal.tar.gz && ./AmikaNG-{ver}/install.sh"]
        elif p.get("distro", {}).get("is_rpm"):
            pkgs += ["  sudo dnf install -y python3 python3-pip", f"  sudo rpm -Uvh AmikaNG-{ver}-linux-{p['machine']}.rpm",
                     "  # 或通用方式：tar xzf AmikaNG-0.20.0-universal.tar.gz && ./AmikaNG-0.20.0/install.sh"]
        elif p.get("distro", {}).get("is_arch"):
            pkgs += ["  sudo pacman -S --noconfirm python python-pip",
                     "  # 用 PKGBUILD：makepkg -si  （packaging/linux/PKGBUILD）",
                     "  # 或通用方式：tar xzf AmikaNG-0.20.0-universal.tar.gz && ./AmikaNG-0.20.0/install.sh"]
        elif p.get("distro", {}).get("is_alpine"):
            pkgs += ["  sudo apk add python3 py3-pip", "  # 用 APKBUILD：abuild -r  （packaging/linux/APKBUILD）",
                     "  # 或通用方式：tar xzf AmikaNG-0.20.0-universal.tar.gz && ./AmikaNG-0.20.0/install.sh"]
        else:
            pkgs += [f"  # 包管理器 {pm}：优先用通用安装脚本（不依赖发行版包格式）",
                     "  tar xzf AmikaNG-0.20.0-universal.tar.gz && ./AmikaNG-0.20.0/install.sh",
                     "  # 或纯 Python 轮子：pip install amika_ng-0.20.0-py3-none-any.whl"]
        pkgs += [f"  # 纯 Python 轮子（任何发行版/架构通用）：pip install amika_ng-{ver}-py3-none-any.whl",
                 "  amika-ng platform            # 安装后查看平台能力",
                 "  amika-ng chat / amika-ng serve / amika-ng doctor  # 终端/网关/自检（Linux 无 3D 桌宠窗口）"]
    elif p["os"] == "macos":
        pkgs += [f"【macOS · {p['arch_label']}】",
                 "  # 方式 1（推荐，免打包）：通用 tar.gz / wheel",
                 f"  curl -L <下载地址>/AmikaNG-{ver}-universal.tar.gz | tar xz && ./AmikaNG-{ver}/install.sh",
                 f"  python3 -m pip install amika_ng-{ver}-py3-none-any.whl",
                 "  # 方式 2（生成 .pkg 安装包，需在 macOS 上运行）：",
                 "  bash packaging/macos/build_pkg.sh   # 生成 AmikaNG-0.20.0-macos-*.pkg（Apple Silicon 与 Intel 均可）",
                 "  sudo installer -pkg AmikaNG-0.20.0-macos-*.pkg -target /",
                 "  amika-ng platform / amika-ng chat / amika-ng ui   # ui 有 Tk 时开图形窗口"]
    elif p["os"] == "ios":
        pkgs += [f"【iOS / iPadOS · {p['arch_label']}】",
                 "  方式 1（推荐，iPhone/iPad 直接用）：在电脑/服务器上启动移动端 Web/PWA 服务：",
                 f"     amika-ng web --host 0.0.0.0 --port 8765 --token <口令>",
                 "     amika-ng web --lan                 # 自动打印局域网地址，手机扫码/输入即可",
                 "  然后用 iPhone/iPad 的 Safari 打开 http://<电脑局域网IP>:8765/?token=<口令>，",
                 "     Safari 底部「分享」→「添加到主屏幕」→ 桌面出现 AmikaNG 图标，全屏像原生 App 一样使用；",
                 "     支持对话（/平台 /npu /软件 /生成 /生意 /技能 …）、相册/文件/任意格式上传（进入附件库）。",
                 "  方式 2（在 iPhone/iPad 本机离线运行，无需电脑）：App Store 安装免费的 a-Shell（内置 Python 3），",
                 f"     把 AmikaNG-{ver}-universal.tar.gz 放入「文件」→ a-Shell 中执行：",
                 f"     tar xzf AmikaNG-{ver}-universal.tar.gz && cd AmikaNG-{ver} && sh packaging/ios/install-ios.sh",
                 "     amika-ng platform && amika-ng ui --console   # 终端对话；或 amika-ng web 后 Safari 打开 127.0.0.1:8765",
                 "  方式 3（原生 .ipa / App Store 上架，需要 macOS + Xcode + Apple Developer 账号 $99/年）：",
                 "     bash packaging/ios/build_ios.sh   # 用 BeeWare Briefcase 生成 Xcode 工程，再在 Xcode 签名归档 .ipa",
                 "  # 说明：iOS 是封闭沙盒系统，不能像 Linux 那样直接装 .deb/.rpm，也没有 Termux；",
                 "  #       Web/PWA 与 a-Shell 是当前 App Store 规则下无需越狱、无需开发者账号即可用的两条路径；",
                 "  #       Apple Neural Engine 通过 Core ML 规划已接入 npu.py，原生硬件加速需由 Xcode 打包的 App 调用。"]
    elif p["os"] == "android":
        pkgs += [f"【Android · {p['arch_label']} · Termux】",
                 "  1) 从 F-Droid / GitHub 安装 Termux（不要用旧版 Play 商店版）",
                 "  2) 在 Termux 中执行（也在 AmikaNG 的 packaging/android/install-termux.sh 内）：",
                 "     pkg update -y && pkg install -y python",
                 f"     pkg install -y ./amika_ng-{ver}-py3-none-any.whl   # 或 pip install amika_ng-{ver}-py3-none-any.whl",
                 "     amika-ng platform && amika-ng chat",
                 "  3) 可选：pkg install termux-api 以支持用系统程序打开文件（termux-open）",
                 "  # 说明：Android 采用 Termux 终端环境（纯 Python 可在 arm64/armv7 上原生运行）；",
                 "  #      独立的原生 APK 需要 Android SDK/Gradle 另行构建（见 packaging/android/README.md）"]
    elif p["os"] == "windows":
        pkgs += [f"【Windows · {p['arch_label']}】",
                 f"  运行 AmikaNG-Setup-{ver}.exe（支持 x64；ARM64 Windows 可运行 x64 兼容版或使用 py3-none-any 轮子）",
                 f"  # 或：pip install amika_ng-{ver}-py3-none-any.whl && amika-ng chat"]
    else:
        pkgs += ["  通用方式：pip install amika_ng-0.20.0-py3-none-any.whl 或使用通用 tar.gz 内的 install.sh"]
    pkgs += ["", "【全部安装产物】",
             f"  · amika_ng-{ver}-py3-none-any.whl        任何系统 + 任何架构（含 ARM：aarch64/armv7/riscv64）",
             f"  · AmikaNG-{ver}-universal.tar.gz        便携通用包（内含 install.sh，Linux/macOS/Termux 均可）",
             f"  · AmikaNG-{ver}-linux-amd64.deb          Debian/Ubuntu/Mint/Kali/Raspbian（arm64 可重打）",
             f"  · packaging/linux/amika-ng.spec          RPM 源码（Fedora/RHEL/CentOS/Rocky/Alma/openSUSE）",
             f"  · packaging/linux/PKGBUILD               Arch/Manjaro 源码包脚本",
             f"  · packaging/linux/APKBUILD               Alpine 源码包脚本",
             f"  · packaging/macos/build_pkg.sh           macOS .pkg/.app 构建脚本（在 macOS 上执行）",
             f"  · packaging/android/install-termux.sh    Android/Termux 一键安装脚本",
             f"  · amika-ng web [--lan]                   移动端 Web/PWA（iPhone/iPad/Android Safari/Chrome 添加到主屏幕）",
             f"  · packaging/ios/install-ios.sh           iOS 本机 a-Shell 安装脚本（离线运行）",
             f"  · packaging/ios/build_ios.sh             iOS 原生 .ipa 构建脚本（需 macOS + Xcode + Apple 开发者账号）",
             f"  · packaging/ios/README.md                iOS 三种安装方式与限制说明",
             f"  · packaging/windows/msix/build_msix.ps1  Windows 11 自带 Microsoft Store 的 MSIX 打包脚本",
             f"  · packaging/windows/msix/store-submission.md  商店上架说明（需 Partner Center 账号）"]
    return "\n".join(pkgs)


def format_guide(p: Optional[dict] = None) -> str:
    return install_guide(p)


def summary() -> dict:
    p = detect_platform()
    return {"platform": p, "tag": platform_tag(p), "matrix": platform_matrix(p)}


if __name__ == "__main__":  # 便于直接 `python -m amika_ng.platforms`
    import json
    print(format_platform())
    print()
    print(format_matrix())
    print()
    print(install_guide())
    if "--json" in sys.argv:
        print(json.dumps(summary(), ensure_ascii=False, indent=2))