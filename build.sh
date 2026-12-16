#!/bin/bash
# 编译并组装 DeepCleanGent.app，安装到 /Applications
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$DIR/DeepCleanGent.app"
DEST="/Applications/DeepCleanGent.app"
MAIN="$DEST/Contents/MacOS/DeepCleanGent"

echo "==> 停止正在运行的 DeepCleanGent"
osascript -e 'tell application "DeepCleanGent" to quit' >/dev/null 2>&1 || true
sleep 0.6

echo "==> 编译原生外壳"
mkdir -p "$DIR/build"
clang -fobjc-arc -O2 -mmacosx-version-min=11.0 \
      -framework Cocoa -framework WebKit \
      "$DIR/src/main.m" -o "$DIR/build/DeepCleanGent"

echo "==> 生成图标"
if command -v python3 >/dev/null 2>&1 && python3 -c "import PIL" >/dev/null 2>&1; then
    python3 "$DIR/tools/make_icon.py" >/dev/null
elif [ -f "$DIR/assets/AppIcon.icns" ]; then
    cp "$DIR/assets/AppIcon.icns" "$DIR/build/AppIcon.icns"
else
    echo "   (没有 Pillow，跳过图标生成)"
fi

echo "==> 组装应用包"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$DIR/build/DeepCleanGent" "$APP/Contents/MacOS/DeepCleanGent"
if [ -f "$DIR/build/AppIcon.icns" ]; then
    cp "$DIR/build/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
fi
cp -R "$DIR/app" "$APP/Contents/Resources/app"
cp "$DIR/Info.plist" "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"
find "$APP" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$APP" -name "*.pyc" -delete 2>/dev/null || true

echo "==> 签名"
SIGN_ID="${DEEPCLEAN_SIGN_ID:-AgentClear Local Signing}"
if security find-identity -v -p codesigning 2>/dev/null | grep -q "$SIGN_ID"; then
    codesign --force --sign "$SIGN_ID" --identifier com.wilkins.deepcleangent "$APP" \
        || codesign --force --sign - "$APP"
    echo "   已用 $SIGN_ID 签名"
else
    codesign --force --sign - "$APP" 2>/dev/null || true
    echo "   使用 ad-hoc 签名"
fi

echo "==> 安装到 /Applications"
OLD_DEST="$(mktemp -d "${TMPDIR:-/tmp}/deepcleangent-old.XXXXXX")"
if [ -d "$DEST" ]; then mv "$DEST" "$OLD_DEST/old.app" 2>/dev/null || true; fi
cp -R "$APP" "$DEST"
rm -rf "$OLD_DEST" 2>/dev/null || true
echo "==> 完成: $DEST"