#!/usr/bin/env sh
# Amika 自研声学模型训练脚本（0.25.0 阶段1）
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
PY="${AMIKA_PYTHON:-python3}"
exec "$PY" -m amika_ng.selfmodel.speech train --epochs "${1:-260}" ${2:+--out-dir "$2"}
