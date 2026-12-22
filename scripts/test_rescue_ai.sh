#!/usr/bin/env bash
set -euo pipefail
cd /mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat/AmikaNG
BIN=./amika_ng/assets/amika-ai-rescue
M=amika_ng/assets/amika_lm.bin
T=amika_ng/assets/amika_tok.bin
gcc -O2 -static -o amika_ng/assets/amika-ai-rescue scripts/rescue_ai.c -lm
for q in "你好" "你是谁" "如何修复系统引导" "hello"; do
  echo "Q: $q"
  timeout 10 "$BIN" --model "$M" --tokenizer "$T" --prompt "$q" --max-new 48
  echo
done