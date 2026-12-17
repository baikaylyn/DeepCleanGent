#!/usr/bin/env python3
"""从 assets/AppIcon-1024.png 生成 AppIcon.iconset → build/AppIcon.icns。

不依赖 Pillow：只用 macOS 自带的 sips 与 iconutil。
"""
import os
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "AppIcon-1024.png")
BUILD = os.path.join(ROOT, "build")
ICONSET = os.path.join(BUILD, "DeepCleanGent.iconset")
os.makedirs(ICONSET, exist_ok=True)

if not os.path.isfile(SRC):
    raise SystemExit("missing source icon: %s" % SRC)

shutil.copy2(SRC, os.path.join(ICONSET, "icon_512x512@2x.png"))
for size in (16, 32, 128, 256, 512):
    for scale, suffix in ((1, ""), (2, "@2x")):
        px = size * scale
        out = os.path.join(ICONSET, "icon_%dx%d%s.png" % (size, size, suffix))
        subprocess.check_call(["sips", "-z", str(px), str(px), SRC, "--out", out],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

icns = os.path.join(BUILD, "AppIcon.icns")
subprocess.check_call(["iconutil", "-c", "icns", ICONSET, "-o", icns])
shutil.copy2(icns, os.path.join(ROOT, "assets", "AppIcon.icns"))
print(icns)
