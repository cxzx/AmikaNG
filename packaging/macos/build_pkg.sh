#!/usr/bin/env bash
# 在 macOS 上把 AmikaNG.app 打成可分发安装包（.pkg，支持 arm64 / x86_64，Universal 由 Info.plist 架构优先级 + 源码纯 Python 决定）
# 用法：packaging/macos/build_pkg.sh [版本号] [输出目录]
# 需要：macOS + Xcode Command Line Tools（pkgbuild）；在 Linux/Windows 上运行只会给出提示。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
VERSION="${1:-$(python3 -c "import sys; sys.path.insert(0,'$ROOT'); from amika_ng import __version__; print(__version__)" 2>/dev/null || echo 0.16.0)}"
OUT="${2:-$ROOT/dist}"
if [ "$(uname -s)" != "Darwin" ]; then
  echo "提示：build_pkg.sh 需在 macOS 上执行（当前 $(uname -s)）。"
  echo "      Linux 上请使用 packaging/linux/build_deb.sh / build_rpm.sh / build_tarball.sh 或通用 install.sh。"
  exit 0
fi
WORK="$ROOT/build/macos/pkgroot"; rm -rf "$WORK"; mkdir -p "$WORK/Applications" "$WORK/usr/local/bin" "$OUT"
# 1) 构建 .app 到临时目录（利用安装脚本的 --prefix 方式：直接内联构建）
TMPHOME="$ROOT/build/macos/home"; rm -rf "$TMPHOME"; mkdir -p "$TMPHOME"
# 以当前用户安装（HOME 指向临时目录），再把 .app 搬进 pkgroot
HOME="$TMPHOME" bash "$HERE/install-macos.sh"
APP="$TMPHOME/Applications/AmikaNG.app"
cp -a "$APP" "$WORK/Applications/"
# 系统级命令行入口
cat > "$WORK/usr/local/bin/amika-ng" <<'EOF'
#!/bin/sh
exec /Applications/AmikaNG.app/Contents/MacOS/AmikaNG "$@"
EOF
chmod 755 "$WORK/usr/local/bin/amika-ng"
ARCH="$(uname -m)"
PKG="$OUT/AmikaNG-${VERSION}-macos-${ARCH}.pkg"
pkgbuild --root "$WORK" --identifier org.amikang.pkg --version "$VERSION" --install-location / "$PKG"
echo "已生成：$PKG"
echo "（可选）Developer ID 签名与公证：productsign --sign \"Developer ID Installer: 你的证书\" \"$PKG\" \"${PKG%.pkg}-signed.pkg\" && xcrun notarytool submit ..."