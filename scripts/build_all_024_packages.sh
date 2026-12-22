#!/usr/bin/env bash
# Build 0.24.0 Linux/universal/wheel/source artifacts in WSL
set -euo pipefail
ROOT="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat/AmikaNG"
DEL="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat"
VER="0.24.0"
cd "$ROOT"

bash packaging/linux/build_tarball.sh "$VER"

# dpkg-deb requires sane directory perms; /mnt/c drvfs reports 777, so build .deb on ext4
LOCAL_DEB="/tmp/amika-deb-src"
rm -rf "$LOCAL_DEB" && mkdir -p "$LOCAL_DEB"
cp -a amika_ng packaging README.md config.example.json "$LOCAL_DEB/"
( cd "$LOCAL_DEB" && bash packaging/linux/build_deb.sh "$VER" amd64 )
cp "$LOCAL_DEB/dist/AmikaNG-${VER}-linux-amd64.deb" dist/

# wheel
rm -rf /tmp/amika-wheel && mkdir -p /tmp/amika-wheel
python3 -m pip wheel --no-deps --no-build-isolation -w /tmp/amika-wheel . >/tmp/amika-wheel/build.log 2>&1 || {
  echo "PIP WHEEL FAILED"; tail -30 /tmp/amika-wheel/build.log; exit 1;
}
cp /tmp/amika-wheel/amika_ng-${VER}-py3-none-any.whl dist/

# source zip
SRC="/tmp/amika-src-${VER}"
rm -rf "$SRC" && mkdir -p "$SRC/AmikaNG-${VER}"
cp -a amika_ng "$SRC/AmikaNG-${VER}/amika_ng"
find "$SRC/AmikaNG-${VER}/amika_ng" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
cp -a rescue "$SRC/AmikaNG-${VER}/rescue"
cp -a packaging "$SRC/AmikaNG-${VER}/packaging"
cp -a installer "$SRC/AmikaNG-${VER}/installer"
cp -a scripts "$SRC/AmikaNG-${VER}/scripts"
cp -a tests "$SRC/AmikaNG-${VER}/tests"
cp -a integrations "$SRC/AmikaNG-${VER}/integrations" 2>/dev/null || true
cp -a samples "$SRC/AmikaNG-${VER}/samples" 2>/dev/null || true
for f in README.md pyproject.toml config.example.json requirements-local.txt doctor.bat setup.bat start_amika_ng.bat start_with_openamika.bat AmikaNG-Background.pyw AmikaNG-Service.py; do
  [ -f "$f" ] && cp "$f" "$SRC/AmikaNG-${VER}/"
done
( cd "$SRC" && python3 -m zipfile -c "$DEL/AmikaNG-${VER}-src.zip" "AmikaNG-${VER}" )

cp "dist/AmikaNG-${VER}-universal.tar.gz" "$DEL/"
cp "dist/AmikaNG-${VER}-linux-amd64.deb" "$DEL/"
cp "dist/amika_ng-${VER}-py3-none-any.whl" "$DEL/"
echo "PACKAGES_OK"
ls -lh "$DEL/AmikaNG-${VER}-universal.tar.gz" "$DEL/AmikaNG-${VER}-linux-amd64.deb" "$DEL/amika_ng-${VER}-py3-none-any.whl" "$DEL/AmikaNG-${VER}-src.zip"