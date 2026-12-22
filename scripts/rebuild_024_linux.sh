#!/usr/bin/env bash
set -euo pipefail
ROOT="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat/AmikaNG"
DEL="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat"
VER="0.24.0"
cd "$ROOT"
bash packaging/linux/build_tarball.sh "$VER"
LOCAL="/tmp/amika-deb-src"
rm -rf "$LOCAL" && mkdir -p "$LOCAL"
cp -a amika_ng packaging README.md config.example.json "$LOCAL/"
( cd "$LOCAL" && bash packaging/linux/build_deb.sh "$VER" amd64 )
cp "dist/AmikaNG-${VER}-universal.tar.gz" "$DEL/"
cp "dist/AmikaNG-${VER}-universal.zip" "$DEL/" 2>/dev/null || true
cp "$LOCAL/dist/AmikaNG-${VER}-linux-amd64.deb" "$DEL/"
bash scripts/build_src_zip_024.sh
ls -lh "$DEL/AmikaNG-${VER}-"*