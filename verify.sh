#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo "① Python 单元测试"
PYTHONPATH="$DIR/app" /usr/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v

echo "② 原生外壳存在性"
test -x "$DIR/build/DeepCleanGent" && echo "   PASS" || { echo "   缺少 build/DeepCleanGent"; exit 1; }

echo "③ 包内 Python 副本一致"
APP=""
if [ -d "$DIR/DeepCleanGent.app" ]; then APP="$DIR/DeepCleanGent.app"; fi
if [ -z "$APP" ]; then echo "   缺少 DeepCleanGent.app"; exit 1; fi
diff -rq --exclude='__pycache__' --exclude='*.pyc' "$DIR/app" "$APP/Contents/Resources/app" >/dev/null && echo "   一致" || { echo "   不一致"; exit 1; }

echo "④ 内置 llama.cpp 运行时"
test -x "$APP/Contents/Resources/llama/llama-server" && echo "   PASS" || { echo "   缺少 llama-server"; exit 1; }

echo "⑤ 签名校验"
codesign --verify --deep --strict "$APP" && echo "   PASS"

echo "== 全部通过 =="