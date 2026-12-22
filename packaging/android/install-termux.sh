#!/usr/bin/env bash
# AmikaNG 0.21.0 Android / Termux 安装脚本（ARM64 / ARMv7 / x86_64 模拟器均可；纯 Python，无需 root）
# 在 Android 上先安装 Termux（推荐 F-Droid 版：https://f-droid.org/packages/com.termux/ ），然后执行：
#   pkg install -y bash
#   bash install-termux.sh
# 可选：termux-setup-storage  （授权后可在助手里上传/生成文件到 /sdcard）
# 卸载：bash install-termux.sh --uninstall
set -euo pipefail

VERSION="0.21.0"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_SRC=""
for cand in "$SCRIPT_DIR" "$SCRIPT_DIR/../.." "$SCRIPT_DIR/.."; do
  if [ -f "$cand/amika_ng/__init__.py" ]; then APP_SRC="$(cd "$cand" && pwd)"; break; fi
done

UNINSTALL=0; FORCE=0
for a in "$@"; do
  case "$a" in
    --uninstall) UNINSTALL=1 ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "未知参数：$a" >&2; exit 2 ;;
  esac
done

IS_TERMUX=0
case "${PREFIX:-}" in *com.termux*) IS_TERMUX=1 ;; esac
if [ "$IS_TERMUX" = "0" ] && [ "$FORCE" = "0" ]; then
  echo "错误：当前环境不是 Termux（PREFIX=${PREFIX:-未设置}）。" >&2
  echo "  在 Android 上：从 F-Droid 安装 Termux → 打开 → 执行本脚本。" >&2
  echo "  在 Linux/macOS 上：请用 packaging/linux/install.sh（同一套源码）。" >&2
  echo "  如确实要在非 Termux 环境测试，可加 --force。" >&2
  exit 1
fi
PREFIX_DIR="${PREFIX:-$HOME/.local}"
APP_DIR="$PREFIX_DIR/share/amika-ng"
BIN_DIR="$PREFIX_DIR/bin"

if [ "$UNINSTALL" = "1" ]; then
  rm -rf "$APP_DIR" "$BIN_DIR/amika-ng" 2>/dev/null || true
  echo "已卸载 AmikaNG（$APP_DIR）。"
  exit 0
fi

if [ -z "$APP_SRC" ]; then
  echo "错误：找不到 amika_ng 源码目录（请把本脚本与 amika_ng/ 放在同一解压包内运行）。" >&2
  exit 1
fi

# 1) 确保 Python 可用（Termux 上 Python 包名就是 python）
PY=""
for c in python3 python; do if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi; done
if [ -z "$PY" ]; then
  if command -v pkg >/dev/null 2>&1; then
    echo "未检测到 Python，正在通过 pkg 安装 python …"
    pkg update -y >/dev/null 2>&1 || true
    pkg install -y python
    PY="python"
  else
    echo "错误：未找到 python3（请先 pkg install -y python）。" >&2
    exit 1
  fi
fi
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' || { echo "错误：需要 Python 3.9+（当前 $("$PY" -V 2>&1)）。" >&2; exit 1; }
PY_PATH="$(command -v "$PY")"

echo "正在安装 AmikaNG $VERSION（Android/Termux，$(uname -m)）→ $APP_DIR"

# 2) 优先安装同目录/上级目录里的纯 Python wheel（py3-none-any，全架构通用）
WHL="$(ls -1 "$SCRIPT_DIR"/../amika_ng-*.whl "$SCRIPT_DIR"/amika_ng-*.whl 2>/dev/null | head -1 || true)"
INSTALLED_BY_PIP=0
if [ -n "$WHL" ] && "$PY" -m pip --version >/dev/null 2>&1; then
  if "$PY" -m pip install --upgrade --no-deps --no-compile "$WHL"; then INSTALLED_BY_PIP=1; fi
fi

if [ "$INSTALLED_BY_PIP" = "0" ]; then
  # 3) 离线源码安装：直接复制到 $PREFIX/share/amika-ng（不需要 pip / 不需要联网）
  mkdir -p "$APP_DIR" "$BIN_DIR"
  rm -rf "$APP_DIR/amika_ng" "$APP_DIR/packaging"
  cp -a "$APP_SRC/amika_ng" "$APP_DIR/amika_ng"
  [ -d "$APP_SRC/packaging" ] && cp -a "$APP_SRC/packaging" "$APP_DIR/packaging"
  for f in README.md config.example.json; do [ -f "$APP_SRC/$f" ] && cp "$APP_SRC/$f" "$APP_DIR/$f" || true; done
  find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  [ -f "$APP_DIR/config.example.json" ] && [ ! -f "$APP_DIR/config.json" ] && cp "$APP_DIR/config.example.json" "$APP_DIR/config.json" || true
  if [ "$IS_TERMUX" = "1" ]; then SH_BIN="$PREFIX_DIR/bin/sh"; else SH_BIN="/bin/sh"; fi
  cat > "$BIN_DIR/amika-ng" <<EOF
#!$SH_BIN
# AmikaNG 启动器（install-termux.sh 生成）
export PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PY_PATH" -m amika_ng.cli "\$@"
EOF
  chmod 755 "$BIN_DIR/amika-ng"
fi

if [ "$IS_TERMUX" = "1" ] && [ ! -d "$HOME/storage" ]; then
  echo "提示：尚未授权存储访问。如需在助手里读写 /sdcard 文件，请先执行： termux-setup-storage"
fi
if ! "$PY" -c 'import tkinter' >/dev/null 2>&1; then
  echo "提示：Termux 无 Tkinter，请使用终端模式：amika-ng ui --console"
fi

echo "安装完成 ✔"
echo "  启动助手 : amika-ng ui --console"
echo "  平台信息 : amika-ng platform"
echo "  常用指令 : /软件  /生成 docx 周报  /生意 小店定价  /账本  /技能 搜索词  /平台"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "提示：export PATH=\"$BIN_DIR:\$PATH\"" ;; esac