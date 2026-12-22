#!/usr/bin/env bash
# 构建跨平台通用包（tar.gz + zip）：Linux 全发行版 / macOS（Intel+Apple Silicon）/ Android Termux / ARM
#
# 核心约束：运行时依赖统一收编到程序目录 runtime/pydeps（pip --target，绝不写入宿主机），
#          由 amika_ng.runtime_deps 在启动时统一挂载并 import。
# 用法：
#   packaging/linux/build_tarball.sh [版本号]            # 含运行时依赖（联网收集对应平台 wheel）
#   packaging/linux/build_tarball.sh 0.41.0 --skip-deps  # 只打源码，不收集依赖（离线/仅骨架）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
VERSION="${1:-$(python3 -c "import sys; sys.path.insert(0,'$ROOT'); from amika_ng import __version__; print(__version__)" 2>/dev/null || echo 0.0.0)}"
SKIP_DEPS=0
for a in "$@"; do
  if [ "$a" = "--skip-deps" ]; then SKIP_DEPS=1; fi
done

NAME="AmikaNG-${VERSION}"
STAGE_DIR="$ROOT/build/tarball"; STAGE="$STAGE_DIR/$NAME"; OUT="$ROOT/dist"
rm -rf "$STAGE"; mkdir -p "$STAGE" "$OUT"

# ---- 1) 收集运行时依赖到程序目录（不装宿主机） ----
if [ "$SKIP_DEPS" = "0" ]; then
  echo "==> 收集运行时依赖到程序目录 runtime/pydeps（pip --target，不装宿主机）"
  if [ -f "$ROOT/scripts/ensure_runtime_deps.py" ]; then
    if python3 "$ROOT/scripts/ensure_runtime_deps.py" --target "$STAGE/runtime/pydeps"; then
      echo "    依赖已集成到程序目录 ✔"
    else
      echo "    依赖收集失败：将打包为纯源码包（用户需自行准备依赖）。可先排除 --skip-deps。" >&2
    fi
  else
    echo "    未找到 scripts/ensure_runtime_deps.py，跳过依赖收集。" >&2
  fi
else
  echo "==> --skip-deps：跳过运行时依赖收集"
fi

# ---- 2) 复制程序主体 + 运行时目录（依赖/原生算子）+ 打包骨架 ----
cp -a "$ROOT/amika_ng" "$STAGE/amika_ng"
# runtime：优先复制 STAGE 内已收集的依赖；同时带原生算子与 ASR 资源（若存在）
mkdir -p "$STAGE/runtime"
[ -d "$ROOT/runtime/native" ] && cp -a "$ROOT/runtime/native" "$STAGE/runtime/native"
[ -d "$ROOT/runtime/asr" ] && cp -a "$ROOT/runtime/asr" "$STAGE/runtime/asr"
# 若未在 STAGE 收集到依赖，但项目目录已有 runtime/pydeps，则一并带上（供同平台复用）
if [ ! -d "$STAGE/runtime/pydeps" ] && [ -d "$ROOT/runtime/pydeps" ]; then
  cp -a "$ROOT/runtime/pydeps" "$STAGE/runtime/pydeps"
fi
cp -a "$ROOT/packaging" "$STAGE/packaging"

# ---- 3) 清理缓存 ----
find "$STAGE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE" -name '*.pyc' -delete 2>/dev/null || true

# ---- 4) 安装脚本 + 顶层文件 ----
cp "$HERE/install.sh" "$STAGE/install.sh"; chmod 755 "$STAGE/install.sh"
for f in README.md pyproject.toml config.example.json requirements-local.txt; do
  [ -f "$ROOT/$f" ] && cp "$ROOT/$f" "$STAGE/$f" || true
done

# ---- 5) 顶层快捷脚本 ----
cat > "$STAGE/start.sh" <<'EOF'
#!/bin/sh
# 不安装直接运行（Linux / macOS / Termux 均可；依赖已集成在 runtime/pydeps）
DIR="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m amika_ng.cli "$@"
EOF
chmod 755 "$STAGE/start.sh"
cat > "$STAGE/start.cmd" <<'EOF'
@echo off
rem 不安装直接运行（Windows 10/11，PowerShell/cmd 均可；需 Python 3.9+）
set "PYTHONPATH=%~dp0"
python -m amika_ng.cli %*
EOF

# ---- 6) 打包 ----
( cd "$STAGE_DIR" && tar --exclude='__pycache__' --exclude='*.pyc' -czf "$OUT/${NAME}-universal.tar.gz" "$NAME" )
( cd "$STAGE_DIR" && rm -f "$OUT/${NAME}-universal.zip" && \
  if command -v zip >/dev/null 2>&1; then zip -qr "$OUT/${NAME}-universal.zip" "$NAME"; \
  else python3 -m zipfile -c "$OUT/${NAME}-universal.zip" "$NAME"; fi )
( cd "$OUT" && sha256sum "${NAME}-universal.tar.gz" "${NAME}-universal.zip" > "${NAME}-universal.sha256" 2>/dev/null || true )

echo "已生成："
ls -lh "$OUT/${NAME}-universal.tar.gz" "$OUT/${NAME}-universal.zip" 2>/dev/null || true
echo "运行时依赖：$([ -d "$STAGE/runtime/pydeps" ] && echo 已集成到程序目录 runtime/pydeps || echo 未集成（--skip-deps）)"
