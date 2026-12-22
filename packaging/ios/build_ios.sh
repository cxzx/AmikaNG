#!/usr/bin/env bash
# AmikaNG 0.21.0 - optional native iOS / iPadOS .ipa build helper (requires macOS + Xcode + Apple Developer account)
#
# What this script does on macOS:
#   1. Checks Xcode / xcodebuild / briefcase availability
#   2. Stages a Briefcase project (amika_ng sources + pyproject.toml with [tool.briefcase]) in build/ios-briefcase
#   3. Runs `briefcase create iOS`, then `briefcase build iOS` to produce an Xcode project
#   4. Prints the exact xcodebuild archive/export commands for a signed .ipa (signing needs your Team ID)
#
# Without macOS/Xcode the script does not fake a package: it prints the three supported iOS routes and exits 0.
#
# Usage:
#   bash packaging/ios/build_ios.sh [--team-id XXXXXXXXXX] [--device "iPhone 15"]
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
VERSION="0.21.0"
TEAM_ID=""
DEVICE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --team-id) TEAM_ID="${2:-}"; shift 2 ;;
    --team-id=*) TEAM_ID="${1#*=}"; shift ;;
    --device) DEVICE="${2:-}"; shift 2 ;;
    --device=*) DEVICE="${1#*=}"; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ "$(uname -s 2>/dev/null || true)" != "Darwin" ]; then
  cat <<'MSG'
[build_ios] 当前不是 macOS，无法生成/签名 iOS 原生 .ipa（Apple 工具链仅存在于 macOS + Xcode）。

在 iPhone/iPad 上使用 AmikaNG 还有两条无需本脚本的现成路径：
  1) 电脑上运行：amika-ng web --lan
     iPhone/iPad 用 Safari 打开打印出的局域网地址 →「分享」→「添加到主屏幕」→ 全屏 PWA App；
     支持对话与相册/文件上传。这是当前 App Store 规则下最简单、无需开发者账号的方案。
  2) 不借助电脑：App Store 安装免费的 a-Shell，解压 AmikaNG-0.21.0-universal.tar.gz 后执行：
     sh packaging/ios/install-ios.sh
     然后 ~/bin/amika-ng ui --console 或 ~/bin/amika-ng web（Safari 打开 127.0.0.1:8765）。
原生 .ipa 上架 App Store 需要：macOS 13+、Xcode 15+、Apple Developer Program（$99/年）与签名证书。
MSG
  exit 0
fi

if ! command -v xcodebuild >/dev/null 2>&1; then
  echo "[build_ios] 未找到 xcodebuild：请先安装 Xcode 并在「设置 → 位置」选择 Command Line Tools。" >&2
  exit 1
fi

STAGE="$ROOT/build/ios-briefcase"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/amika_ng" "$STAGE/amika_ng"
find "$STAGE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
cp "$HERE/briefcase.toml.example" "$STAGE/pyproject.toml"
cp "$ROOT/README.md" "$STAGE/README.md" 2>/dev/null || true
cat > "$STAGE/LICENSE" <<'EOF'
AmikaNG - provided as-is for local use.
EOF
mkdir -p "$STAGE/packaging/ios/Assets"

if ! python3 -m pip show briefcase >/dev/null 2>&1; then
  echo "[build_ios] 未安装 BeeWare Briefcase。请先执行：python3 -m pip install briefcase" >&2
  echo "           安装后重新运行：bash packaging/ios/build_ios.sh" >&2
  exit 1
fi

cd "$STAGE"
echo "[build_ios] 1/2 briefcase create iOS ..."
python3 -m briefcase create iOS
echo "[build_ios] 2/2 briefcase build iOS ..."
python3 -m briefcase build iOS

XCODE_PROJ="$(find "$STAGE/build" -maxdepth 4 -name '*.xcodeproj' -type d 2>/dev/null | head -n 1 || true)"
cat <<MSG

[build_ios] Xcode 工程已生成：${XCODE_PROJ:-$STAGE/build/briefcase/ios}
下一步（需要你的 Apple Developer Team ID 才能签名打包）：
  1) 用 Xcode 打开上面的 .xcodeproj，Bundle Identifier 改为你自己的（com.amikang 需在开发者账号注册）。
  2) 若拿到 Team ID，可改运行：bash packaging/ios/build_ios.sh --team-id ${TEAM_ID:-你的TeamID}
MSG

if [ -n "$TEAM_ID" ] && [ -n "$XCODE_PROJ" ]; then
  echo "[build_ios] 开始 archive（Team ID: $TEAM_ID）…"
  xcodebuild -project "$XCODE_PROJ" -scheme AmikaNG -configuration Release \
    -destination 'generic/platform=iOS' -archivePath "$STAGE/build/AmikaNG.xcarchive" \
    DEVELOPMENT_TEAM="$TEAM_ID" archive
  echo "[build_ios] 归档完成：$STAGE/build/AmikaNG.xcarchive"
  echo "[build_ios] 用 Xcode Organizer 或以下命令导出签名 .ipa（需先导入 Distribution 证书与描述文件）："
  echo "  xcodebuild -exportArchive -archivePath \"$STAGE/build/AmikaNG.xcarchive\" -exportOptionsPlist ExportOptions.plist -exportPath \"$STAGE/build/ipa\""
  echo "  然后在 App Store Connect / Transporter 上传 .ipa 提交审核。"
fi