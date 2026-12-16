#!/bin/bash
# 构建 0.2.x DMG 安装包（模型文件不打包，首次使用在 App 内下载）
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
./build.sh
APP="$DIR/DeepCleanGent.app"
VER=$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist")
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/dcg-dmg.XXXXXX")"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
OUT="$DIR/build/DeepCleanGent-$VER.dmg"
hdiutil create -volname "DeepCleanGent $VER" -srcfolder "$STAGE" -ov -format UDZO "$OUT" >/dev/null
rm -rf "$STAGE"
hdiutil verify "$OUT" >/dev/null
echo "DMG: $OUT"
ls -lh "$OUT" | awk '{print "size:", $5}'
shasum -a 256 "$OUT"
