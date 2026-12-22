#!/usr/bin/env bash
# AmikaNG 0.21.0 macOS 安装脚本（支持 Apple Silicon arm64 与 Intel x86_64，macOS 11 Big Sur 及以上）
# 用法（在 macOS 上执行）：
#   ./install-macos.sh              安装 AmikaNG.app 到 ~/Applications，并在 ~/.local/bin 放命令行 amika-ng
#   sudo ./install-macos.sh         安装到 /Applications 与 /usr/local/bin（所有用户可用）
#   ./install-macos.sh --uninstall  卸载
# 说明：App 源码为纯 Python 内置在 AmikaNG.app/Contents/Resources/app，无需联网安装依赖。
set -euo pipefail

VERSION="0.21.0"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_SRC=""
for cand in "$SCRIPT_DIR" "$SCRIPT_DIR/../.." "$SCRIPT_DIR/.."; do
  if [ -f "$cand/amika_ng/__init__.py" ]; then APP_SRC="$(cd "$cand" && pwd)"; break; fi
done
if [ -z "$APP_SRC" ]; then echo "错误：找不到 amika_ng 源码目录" >&2; exit 1; fi

UNINSTALL=0; SYSTEM=0
for a in "$@"; do
  case "$a" in
    --uninstall) UNINSTALL=1 ;;
    --system) SYSTEM=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "未知参数：$a" >&2; exit 2 ;;
  esac
done

if [ "$SYSTEM" = "1" ] || [ "$(id -u)" = "0" ]; then
  APPS_DIR="/Applications"; BIN_DIR="/usr/local/bin"
else
  APPS_DIR="$HOME/Applications"; BIN_DIR="$HOME/.local/bin"
fi
BUNDLE="$APPS_DIR/AmikaNG.app"

if [ "$UNINSTALL" = "1" ]; then
  rm -rf "$BUNDLE" "$BIN_DIR/amika-ng"
  echo "已卸载 AmikaNG（$BUNDLE）。"
  exit 0
fi

if [ "$(uname -s)" != "Darwin" ]; then
  echo "错误：本脚本只能在 macOS 上安装 .app 包（当前系统：$(uname -s)）。" >&2
  echo "      非 macOS 环境请用 packaging/linux/install.sh 或直接运行源码（纯 Python 跨平台）。" >&2
  exit 1
fi
ARCH="$(uname -m)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "错误：未找到 python3。请先执行 xcode-select --install ，或安装 https://www.python.org/downloads/macos/ 。" >&2
  exit 1
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' || { echo "错误：需要 Python 3.9+（当前 $(python3 -V)）。" >&2; exit 1; }
if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  echo "提示：当前 python3 没有 tkinter，图形窗口不可用（终端模式 amika-ng ui --console 可用）。"
  echo "      需要图形界面：用 python.org 官方安装包，或 brew install python-tk 。"
fi

echo "正在安装 AmikaNG $VERSION（macOS $ARCH）→ $BUNDLE"
rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources/app" "$BIN_DIR"
cp -a "$APP_SRC/amika_ng" "$BUNDLE/Contents/Resources/app/amika_ng"
[ -d "$APP_SRC/packaging" ] && cp -a "$APP_SRC/packaging" "$BUNDLE/Contents/Resources/app/packaging"
for f in README.md config.example.json; do
  [ -f "$APP_SRC/$f" ] && cp "$APP_SRC/$f" "$BUNDLE/Contents/Resources/app/$f" || true
done
find "$BUNDLE/Contents/Resources/app" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
[ -f "$APP_SRC/packaging/linux/amika-ng.svg" ] && cp "$APP_SRC/packaging/linux/amika-ng.svg" "$BUNDLE/Contents/Resources/amika-ng.svg" || true

cat > "$BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>AmikaNG</string>
  <key>CFBundleDisplayName</key><string>AmikaNG</string>
  <key>CFBundleIdentifier</key><string>org.amikang.app</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleExecutable</key><string>AmikaNG</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSArchitecturePriority</key>
  <array><string>arm64</string><string>x86_64</string></array>
  <key>NSHumanReadableCopyright</key><string>AmikaNG ${VERSION}</string>
</dict>
</plist>
EOF

cat > "$BUNDLE/Contents/MacOS/AmikaNG" <<'EOF'
#!/bin/bash
# AmikaNG.app 启动器：默认打开图形窗口；带参数时按命令行执行（如 --console / platform）
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HERE/../Resources/app"
PY="$(command -v python3 || true)"
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>/dev/null; then
  osascript -e 'display alert "缺少 Python 3.9+" message "请先安装 Xcode Command Line Tools（xcode-select --install）或从 python.org 安装 Python 3.9 以上版本。" as critical' >/dev/null 2>&1 || true
  echo "缺少 Python 3.9+" >&2
  exit 1
fi
export PYTHONPATH="$APP${PYTHONPATH:+:$PYTHONPATH}"
if [ "$#" -eq 0 ]; then
  exec "$PY" -m amika_ng.cli ui
fi
exec "$PY" -m amika_ng.cli "$@"
EOF
chmod 755 "$BUNDLE/Contents/MacOS/AmikaNG"

cat > "$BIN_DIR/amika-ng" <<EOF
#!/bin/sh
# AmikaNG 命令行入口（macOS）
exec "$BUNDLE/Contents/MacOS/AmikaNG" "\$@"
EOF
chmod 755 "$BIN_DIR/amika-ng"
# 去掉隔离属性（若从网络下载）
xattr -dr com.apple.quarantine "$BUNDLE" >/dev/null 2>&1 || true

echo "安装完成 ✔"
echo "  双击启动   : $BUNDLE"
echo "  终端助手   : amika-ng ui --console"
echo "  图形窗口   : amika-ng ui"
echo "  平台信息   : amika-ng platform"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "提示：$BIN_DIR 不在 PATH 中，可执行： export PATH=\"$BIN_DIR:\$PATH\"" ;; esac