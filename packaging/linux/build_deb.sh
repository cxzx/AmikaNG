#!/usr/bin/env bash
# 构建 Debian/Ubuntu/Kali/Mint/Raspberry Pi OS 等 apt 系发行版的 .deb 安装包（纯 Python，Architecture: all 或按本机架构）
# 用法：packaging/linux/build_deb.sh [版本号] [deb架构]
#   在 ARM 机器（树莓派 / ARM 云主机）上运行时自动使用 arm64/armhf 架构。
# 依赖：dpkg-deb（Debian 系自带；其他系统可用 `apt install dpkg-dev` 或直接交付源码由目标机构建）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
VERSION="${1:-$(python3 -c "import sys; sys.path.insert(0,'$ROOT'); from amika_ng import __version__; print(__version__)")}"
case "$(uname -m)" in
  x86_64|amd64) DEF_ARCH="amd64" ;;
  aarch64|arm64) DEF_ARCH="arm64" ;;
  armv7l|armv7*) DEF_ARCH="armhf" ;;
  i386|i686) DEF_ARCH="i386" ;;
  riscv64) DEF_ARCH="riscv64" ;;
  *) DEF_ARCH="all" ;;
esac
ARCH="${2:-$DEF_ARCH}"
WORK="$ROOT/build/linux/deb"
STAGE="$WORK/amika-ng_${VERSION}_${ARCH}"
OUT="$ROOT/dist"
rm -rf "$STAGE"; mkdir -p "$STAGE/DEBIAN" "$STAGE/opt/amika-ng" "$STAGE/usr/bin" "$STAGE/usr/share/applications" \
  "$STAGE/usr/share/icons/hicolor/scalable/apps" "$OUT"

cp -a "$ROOT/amika_ng" "$STAGE/opt/amika-ng/amika_ng"
find "$STAGE/opt/amika-ng/amika_ng" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
cp -a "$ROOT/packaging" "$STAGE/opt/amika-ng/packaging"
[ -f "$ROOT/README.md" ] && cp "$ROOT/README.md" "$STAGE/opt/amika-ng/README.md"
[ -f "$ROOT/config.example.json" ] && cp "$ROOT/config.example.json" "$STAGE/opt/amika-ng/config.example.json"
install -m755 "$HERE/amika-ng-wrapper" "$STAGE/usr/bin/amika-ng"
cat > "$STAGE/usr/bin/amika-ng-gui" <<'EOF'
#!/bin/sh
exec amika-ng ui "$@"
EOF
chmod 755 "$STAGE/usr/bin/amika-ng-gui"
sed "s|@BIN@|/usr/bin/amika-ng|g" "$HERE/amika-ng.desktop" > "$STAGE/usr/share/applications/amika-ng.desktop"
install -m644 "$HERE/amika-ng.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/amika-ng.svg"
INSTALLED_KB="$(du -sk "$STAGE/opt/amika-ng" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: amika-ng
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: AmikaNG <amika-ng@localhost>
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.9)
Recommends: python3-tk, xdg-utils
Suggests: libreoffice, ffmpeg, git
Description: AmikaNG local-first AI desktop assistant
 AmikaNG is a pure-Python local-first AI desktop assistant with built-in
 office document generation (DOCX/XLSX/PPTX/PDF/SVG), business consulting
 tools, DSH skill hub mirror, local app discovery/launch/install and
 disk-aware storage. Runs on Windows, macOS, every Linux distribution,
 Android (Termux) and ARM boards.
EOF
cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database /usr/share/applications >/dev/null 2>&1 || true; fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true; fi
echo "AmikaNG 已安装：终端运行 amika-ng ui --console ，图形运行 amika-ng ui ，或从应用菜单启动。"
EOF
chmod 755 "$STAGE/DEBIAN/postinst"
cat > "$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
  if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database /usr/share/applications >/dev/null 2>&1 || true; fi
fi
EOF
chmod 755 "$STAGE/DEBIAN/postrm"
PKG="$OUT/AmikaNG-${VERSION}-linux-${ARCH}.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$PKG" >/dev/null
echo "已生成：$PKG ($(du -h "$PKG" | cut -f1))"