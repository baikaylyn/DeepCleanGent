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
clang -fobjc-arc -O2 -mmacosx-version-min=11.0 -arch arm64 -arch x86_64 \
      -framework Cocoa -framework WebKit \
      "$DIR/src/main.m" -o "$DIR/build/DeepCleanGent"

echo "==> 准备 llama.cpp 运行时"
LLAMA_DIR="$DIR/vendor/llama"
if [ ! -x "$LLAMA_DIR/llama-server" ]; then
    mkdir -p "$DIR/vendor"
    TMP_LLAMA="$(mktemp -d "${TMPDIR:-/tmp}/dcg-llama.XXXXXX")"
    ASSET="llama-b13375-bin-macos-arm64.tar.gz"
    OK=0
    for URL in \
        "https://github.com/ggml-org/llama.cpp/releases/download/b13375/$ASSET" \
        "https://gh-proxy.com/https://github.com/ggml-org/llama.cpp/releases/download/b13375/$ASSET" \
        "https://ghfast.top/https://github.com/ggml-org/llama.cpp/releases/download/b13375/$ASSET"; do
        if curl -fL --connect-timeout 10 --max-time 180 "$URL" -o "$TMP_LLAMA/$ASSET"; then OK=1; break; fi
    done
    if [ "$OK" != "1" ]; then echo "   无法下载 llama.cpp 运行时，可手动放到 $LLAMA_DIR"; rm -rf "$TMP_LLAMA"; exit 1; fi
    tar -xzf "$TMP_LLAMA/$ASSET" -C "$TMP_LLAMA"
    SRC_BIN="$(find "$TMP_LLAMA" -maxdepth 2 -name llama-server -type f | head -1)"
    if [ -z "$SRC_BIN" ]; then echo "   运行时不完整"; rm -rf "$TMP_LLAMA"; exit 1; fi
    mkdir -p "$LLAMA_DIR"
    cp -a "$(dirname "$SRC_BIN")/llama-server" "$(dirname "$SRC_BIN")"/lib*.dylib "$LLAMA_DIR/"
    rm -rf "$TMP_LLAMA"
fi

echo "==> 准备独立 Python 运行时(内置, 用户无需安装 Command Line Tools)"
fetch_python_runtime() {
    local KEY="$1" ASSET_ARCH="$2" DEST="$DIR/vendor/python-$1"
    if [ -x "$DEST/bin/python3" ]; then return 0; fi
    mkdir -p "$DIR/vendor"
    local TMP_PY="$(mktemp -d "${TMPDIR:-/tmp}/dcg-py.XXXXXX")"
    local ASSET="cpython-3.11.18%2B20261215-${ASSET_ARCH}-apple-darwin-install_only.tar.gz"
    local BASE="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/$ASSET"
    local OK=0
    for URL in "$BASE" "https://gh-proxy.com/$BASE" "https://ghfast.top/$BASE"; do
        if curl -fL --connect-timeout 10 --max-time 240 "$URL" -o "$TMP_PY/$ASSET"; then OK=1; break; fi
    done
    if [ "$OK" != "1" ]; then echo "   无法下载 $ASSET，可手动放到 $DEST"; rm -rf "$TMP_PY"; exit 1; fi
    tar -xzf "$TMP_PY/$ASSET" -C "$TMP_PY"
    local SRC="$TMP_PY/python"
    if [ ! -x "$SRC/bin/python3" ]; then echo "   运行时解压不完整"; rm -rf "$TMP_PY"; exit 1; fi
    # 裁剪与本地分析无关的包, 减小安装包体积
    rm -rf "$SRC/lib/python3.11/site-packages" "$SRC/lib/python3.11/test" "$SRC/lib/python3.11/idlelib" \
           "$SRC/lib/python3.11/tkinter" "$SRC/lib/python3.11/ensurepip" "$SRC/lib/python3.11/turtledemo" \
           "$SRC"/bin/pip* "$SRC"/bin/idle* "$SRC"/bin/2to3* "$SRC"/bin/pydoc* \
           "$SRC"/lib/tcl9* "$SRC"/lib/tk9* "$SRC"/lib/itcl* "$SRC"/lib/thread* "$SRC"/lib/libtcl* "$SRC"/lib/libtk*
    rm -rf "$DEST"
    mv "$SRC" "$DEST"
    rm -rf "$TMP_PY"
}
fetch_python_runtime arm64 aarch64
fetch_python_runtime x64 x86_64

echo "==> 生成图标"
if [ -f "$DIR/assets/AppIcon-1024.png" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    python3 "$DIR/tools/make_icon.py" >/dev/null
elif [ -f "$DIR/assets/AppIcon.icns" ]; then
    cp "$DIR/assets/AppIcon.icns" "$DIR/build/AppIcon.icns"
else
    echo "   (缺少图标源文件，跳过图标生成)"
fi

echo "==> 组装应用包"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$DIR/build/DeepCleanGent" "$APP/Contents/MacOS/DeepCleanGent"
if [ -f "$DIR/build/AppIcon.icns" ]; then
    cp "$DIR/build/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
fi
cp -R "$DIR/app" "$APP/Contents/Resources/app"
cp -R "$LLAMA_DIR" "$APP/Contents/Resources/llama"
cp -R "$DIR/vendor/python-arm64" "$APP/Contents/Resources/python-arm64"
cp -R "$DIR/vendor/python-x64" "$APP/Contents/Resources/python-x64"
cp "$DIR/Info.plist" "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"
find "$APP" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$APP" -name "*.pyc" -delete 2>/dev/null || true

echo "==> 签名"
SIGN_ID="${DEEPCLEAN_SIGN_ID:-AgentClear Local Signing}"
if ! security find-identity -v -p codesigning 2>/dev/null | grep -q "$SIGN_ID"; then
    SIGN_ID="-"
fi
for CODE_DIR in "$APP/Contents/Resources/llama" "$APP/Contents/Resources/python-arm64" "$APP/Contents/Resources/python-x64"; do
    [ -d "$CODE_DIR" ] || continue
    while IFS= read -r f; do
        if file "$f" 2>/dev/null | grep -q "Mach-O"; then
            codesign --force --sign "$SIGN_ID" "$f" >/dev/null 2>&1 || true
        fi
    done < <(find "$CODE_DIR" -type f)
done
if [ "$SIGN_ID" = "-" ]; then
    codesign --force --sign - --identifier com.wilkins.deepcleangent "$APP" 2>/dev/null || true
    echo "   使用 ad-hoc 签名"
else
    codesign --force --sign "$SIGN_ID" --identifier com.wilkins.deepcleangent "$APP" \
        || codesign --force --sign - "$APP"
    echo "   已用 $SIGN_ID 签名"
fi

echo "==> 安装到 /Applications"
OLD_DEST="$(mktemp -d "${TMPDIR:-/tmp}/deepcleangent-old.XXXXXX")"
if [ -d "$DEST" ]; then mv "$DEST" "$OLD_DEST/old.app" 2>/dev/null || true; fi
cp -R "$APP" "$DEST"
rm -rf "$OLD_DEST" 2>/dev/null || true
echo "==> 完成: $DEST"