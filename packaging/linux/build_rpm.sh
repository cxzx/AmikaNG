#!/usr/bin/env bash
# 构建 Fedora / RHEL / CentOS / Rocky / Alma / openSUSE 等 RPM 系发行版的 .rpm 安装包
# 用法：packaging/linux/build_rpm.sh [版本号]
# 需要：rpm-build（Fedora 系：sudo dnf install -y rpm-build；openSUSE：sudo zypper install -y rpm-build）
# 没有 rpmbuild 时仍会生成可用的 spec 与源码包（build/linux/rpm/），可拷到任意 RPM 机器执行 rpmbuild -ba。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
VERSION="${1:-$(python3 -c "import sys; sys.path.insert(0,'$ROOT'); from amika_ng import __version__; print(__version__)")}"
NAME="amika-ng-${VERSION}"
WORK="$ROOT/build/linux/rpm"
TOP="$WORK/topdir"
rm -rf "$WORK"; mkdir -p "$TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS} "$ROOT/dist"
SRC="$WORK/$NAME"
mkdir -p "$SRC"
cp -a "$ROOT/amika_ng" "$ROOT/packaging" "$SRC/"
find "$SRC" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
for f in README.md config.example.json; do [ -f "$ROOT/$f" ] && cp "$ROOT/$f" "$SRC/$f" || true; done
( cd "$WORK" && tar --exclude='__pycache__' -czf "$TOP/SOURCES/${NAME}.tar.gz" "$NAME" )
sed "s|@VERSION@|${VERSION}|g" "$HERE/amika-ng.spec.in" > "$TOP/SPECS/amika-ng.spec"

if ! command -v rpmbuild >/dev/null 2>&1; then
  echo "未找到 rpmbuild：已生成 spec 与源码包，未产出 .rpm。"
  echo "  spec    : $TOP/SPECS/amika-ng.spec"
  echo "  源码包  : $TOP/SOURCES/${NAME}.tar.gz"
  echo "  在 Fedora/RHEL/openSUSE 上执行："
  echo "    cp $TOP/SPECS/amika-ng.spec . && rpmbuild --define \"_topdir $TOP\" -ba amika-ng.spec"
  echo "  或安装 rpm-build 后重跑本脚本。"
  exit 0
fi
rpmbuild --define "_topdir $TOP" -ba "$TOP/SPECS/amika-ng.spec" >/dev/null
RPM="$(find "$TOP/RPMS" -name '*.rpm' | head -1)"
cp "$RPM" "$ROOT/dist/AmikaNG-${VERSION}-linux-$(uname -m).rpm"
echo "已生成：$ROOT/dist/AmikaNG-${VERSION}-linux-$(uname -m).rpm"