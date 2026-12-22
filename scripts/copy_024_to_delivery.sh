#!/usr/bin/env bash
set -euo pipefail
P="/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat"
cp /AmikaNG-0.24.0-linux-amd64.deb "$P/"
cp /AmikaNG-0.24.0-universal.tar.gz "$P/"
cp /amika_ng-0.24.0-py3-none-any.whl "$P/"
rm -f /AmikaNG-0.24.0-linux-amd64.deb /AmikaNG-0.24.0-universal.tar.gz /amika_ng-0.24.0-py3-none-any.whl
ls -lh "$P"/*0.24.0*