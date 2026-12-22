#!/usr/bin/env bash
set -euo pipefail
ROOT="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat/AmikaNG"
DEL="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat"
VER="0.24.0"
cd "$ROOT"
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
rm -f "$DEL/AmikaNG-${VER}-src.zip"
( cd "$SRC" && python3 -m zipfile -c "$DEL/AmikaNG-${VER}-src.zip" "AmikaNG-${VER}" )
ls -lh "$DEL/AmikaNG-${VER}-src.zip"