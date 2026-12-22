#!/usr/bin/env bash
# AmikaNG 0.41.0 通用安装脚本（纯 Python，支持任意 Linux 发行版 / macOS / Android Termux / ARM）
# 用法：
#   ./install.sh                 安装到当前用户（Linux/macOS：~/.local；Termux：$PREFIX）
#   sudo ./install.sh            安装到系统（Linux：/opt/amika-ng + /usr/local/bin）
#   ./install.sh --prefix DIR    指定前缀安装
#   ./install.sh --uninstall     卸载
set -euo pipefail

VERSION="0.41.0"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_SRC=""
for cand in "$SCRIPT_DIR" "$SCRIPT_DIR/../.." "$SCRIPT_DIR/.."; do
  if [ -f "$cand/amika_ng/__init__.py" ]; then APP_SRC="$(cd "$cand" && pwd)"; break; fi
done
if [ -z "$APP_SRC" ]; then
  echo "错误：找不到 amika_ng 源码目录（请把本脚本放在 AmikaNG 解压目录或 packaging/linux 下运行）" >&2
  exit 1
fi

MODE="user"; PREFIX_OVERRIDE=""; UNINSTALL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --uninstall) UNINSTALL=1 ;;
    --prefix) shift; PREFIX_OVERRIDE="${1:-}"; [ -n "$PREFIX_OVERRIDE" ] || { echo "--prefix 需要一个目录" >&2; exit 2; } ;;
    --system) MODE="system" ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
  shift
done

IS_TERMUX=0
case "${PREFIX:-}" in *com.termux*) IS_TERMUX=1 ;; esac
if [ "$IS_TERMUX" = "1" ]; then
  APP_DIR="$PREFIX/share/amika-ng"; BIN_DIR="$PREFIX/bin"; DESKTOP_DIR=""
elif [ -n "$PREFIX_OVERRIDE" ]; then
  APP_DIR="$PREFIX_OVERRIDE/share/amika-ng"; BIN_DIR="$PREFIX_OVERRIDE/bin"
  DESKTOP_DIR="$PREFIX_OVERRIDE/share/applications"
elif [ "$(id -u)" = "0" ] || [ "$MODE" = "system" ]; then
  if [ "$MODE" = "user" ]; then echo "提示：当前是 root，将安装到系统目录。" >&2; fi
  APP_DIR="/opt/amika-ng"; BIN_DIR="/usr/local/bin"; DESKTOP_DIR="/usr/share/applications"
else
  APP_DIR="$HOME/.local/share/amika-ng"; BIN_DIR="$HOME/.local/bin"; DESKTOP_DIR="$HOME/.local/share/applications"
fi

if [ "$UNINSTALL" = "1" ]; then
  rm -rf "$APP_DIR" "$BIN_DIR/amika-ng" "$BIN_DIR/amika-ng-gui" "$DESKTOP_DIR/amika-ng.desktop" 2>/dev/null || true
  echo "已卸载 AmikaNG（$APP_DIR）。"
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "错误：未找到 python3（需要 Python 3.9+）。" >&2
  cat >&2 <<'HINT'
安装提示：
  Debian/Ubuntu/Kali/Mint : sudo apt install -y python3 python3-tk
  Fedora/RHEL/CentOS/Rocky: sudo dnf install -y python3 python3-tkinter
  Arch/Manjaro/EndeavourOS : sudo pacman -S --needed python tk
  openSUSE                 : sudo zypper install -y python3 python3-tk
  Alpine/PostmarketOS      : sudo apk add python3 py3-tk
  Void Linux               : sudo xbps-install -y python3 python3-tk
  Solus                    : sudo eopkg install -y python3 python3-tk
  Gentoo                   : sudo emerge dev-lang/python tk
  Android(Termux)          : pkg install -y python
  macOS                    : xcode-select --install 或 brew install python-tk
HINT
  exit 1
fi
PYV="$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo 0.0)"
python3 -c 'import sys; sys.exit(0 if sys.version_info>=(3,9) else 1)' || { echo "错误：Python 版本 $PYV 过低，需要 3.9+。" >&2; exit 1; }

echo "正在安装 AmikaNG $VERSION → $APP_DIR"
mkdir -p "$APP_DIR" "$BIN_DIR"
rm -rf "$APP_DIR/amika_ng"
cp -a "$APP_SRC/amika_ng" "$APP_DIR/amika_ng"
# 运行时依赖与原生算子统一收编到程序目录 runtime/（不装宿主机，由 amika_ng.runtime_deps 挂载）
if [ -d "$APP_SRC/runtime" ]; then
  rm -rf "$APP_DIR/runtime"
  cp -a "$APP_SRC/runtime" "$APP_DIR/runtime"
fi
find "$APP_DIR/amika_ng" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
for f in README.md config.example.json pyproject.toml; do
  [ -f "$APP_SRC/$f" ] && cp -a "$APP_SRC/$f" "$APP_DIR/$f" || true
done
[ -d "$APP_SRC/packaging" ] && cp -a "$APP_SRC/packaging" "$APP_DIR/packaging"
[ -f "$APP_DIR/config.example.json" ] && [ ! -f "$APP_DIR/config.json" ] && cp "$APP_DIR/config.example.json" "$APP_DIR/config.json" || true

cat > "$BIN_DIR/amika-ng" <<EOF
#!/bin/sh
# AmikaNG 启动器（由 install.sh 生成）
export PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m amika_ng.cli "\$@"
EOF
chmod +x "$BIN_DIR/amika-ng"
cat > "$BIN_DIR/amika-ng-gui" <<EOF
#!/bin/sh
exec "$BIN_DIR/amika-ng" ui "\$@"
EOF
chmod +x "$BIN_DIR/amika-ng-gui"

if [ -n "$DESKTOP_DIR" ] && [ -f "$APP_SRC/packaging/linux/amika-ng.desktop" ]; then
  mkdir -p "$DESKTOP_DIR"
  sed "s|@BIN@|$BIN_DIR/amika-ng|g; s|@APP_DIR@|$APP_DIR|g" "$APP_SRC/packaging/linux/amika-ng.desktop" > "$DESKTOP_DIR/amika-ng.desktop"
  chmod 644 "$DESKTOP_DIR/amika-ng.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
fi

if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  echo "提示：未检测到 tkinter，图形窗口不可用；终端模式（amika-ng ui --console / amika-ng chat）仍可正常使用。"
  echo "      需要图形界面请安装：Debian系 python3-tk / Fedora系 python3-tkinter / Arch tk / Termux 不支持 Tk 请用终端。"
fi

echo "安装完成 ✔"
echo "  启动终端助手 : amika-ng ui --console"
echo "  启动图形窗口 : amika-ng ui        （也可点应用菜单里的 AmikaNG）"
echo "  查看平台信息 : amika-ng platform"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "提示：$BIN_DIR 不在 PATH 中，可执行： export PATH=\"$BIN_DIR:\$PATH\"" ;; esac