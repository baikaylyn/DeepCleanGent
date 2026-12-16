#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo "① Python 单元测试"
PYTHONPATH="$DIR/app" /usr/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v

echo "② 原生外壳存在性（Universal: arm64 + x86_64）"
test -x "$DIR/build/DeepCleanGent" || { echo "   缺少 build/DeepCleanGent"; exit 1; }
ARCHS="$(lipo -archs "$DIR/build/DeepCleanGent" 2>/dev/null || true)"
echo "   架构: $ARCHS"
echo "$ARCHS" | grep -q arm64 && echo "$ARCHS" | grep -q x86_64 && echo "   PASS" || { echo "   需要同时包含 arm64 和 x86_64"; exit 1; }

echo "③ 包内 Python 副本一致"
APP=""
if [ -d "$DIR/DeepCleanGent.app" ]; then APP="$DIR/DeepCleanGent.app"; fi
if [ -z "$APP" ]; then echo "   缺少 DeepCleanGent.app"; exit 1; fi
diff -rq --exclude='__pycache__' --exclude='*.pyc' "$DIR/app" "$APP/Contents/Resources/app" >/dev/null && echo "   一致" || { echo "   不一致"; exit 1; }

echo "④ 内置 llama.cpp 运行时"
test -x "$APP/Contents/Resources/llama/llama-server" && echo "   PASS" || { echo "   缺少 llama-server"; exit 1; }

echo "④b 内置独立 Python 运行时"
test -x "$APP/Contents/Resources/python-arm64/bin/python3" || { echo "   缺少 python-arm64"; exit 1; }
test -x "$APP/Contents/Resources/python-x64/bin/python3" || { echo "   缺少 python-x64"; exit 1; }
ARM_OK="$(file "$APP/Contents/Resources/python-arm64/bin/python3")"
X64_OK="$(file "$APP/Contents/Resources/python-x64/bin/python3")"
echo "$ARM_OK" | grep -q arm64 || { echo "   python-arm64 架构不对: $ARM_OK"; exit 1; }
echo "$X64_OK" | grep -q x86_64 || { echo "   python-x64 架构不对: $X64_OK"; exit 1; }
"$APP/Contents/Resources/python-arm64/bin/python3" -c "import ssl,urllib.request,http.server,json" && echo "   PASS" || { echo "   内置 Python 无法运行"; exit 1; }

echo "⑤ 签名校验"
codesign --verify --deep --strict "$APP" && echo "   PASS"

echo "== 全部通过 =="