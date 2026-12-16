#!/usr/bin/env python3
"""生成 DeepCleanGent 的 AppIcon.iconset → AppIcon.icns。"""
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
ICONSET = os.path.join(BUILD, "DeepCleanGent.iconset")
os.makedirs(ICONSET, exist_ok=True)


def make(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(size * 0.06)
    r = int(size * 0.22)
    # 背景渐变（左上青 → 右下紫）
    for y in range(pad, size - pad):
        t = (y - pad) / max(1, size - 2 * pad)
        col = (int(83 + (139 - 83) * t), int(199 + (125 - 199) * t), 255, 255)
        d.line([(pad, y), (size - pad, y)], fill=col)
    # 圆角遮罩
    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([pad, pad, size - pad, size - pad], radius=r, fill=255)
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg.paste(img, (0, 0), mask)
    d = ImageDraw.Draw(bg)
    # 白色 D 与放大镜缺口感
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", int(size * 0.52))
    except Exception:
        font = ImageFont.load_default()
    text = "D"
    box = d.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text(((size - tw) / 2 - box[0], (size - th) / 2 - box[1] - size * 0.02),
           text, font=font, fill=(15, 19, 30, 255))
    return bg


for scale in (16, 32, 128, 256, 512):
    make(scale).save(os.path.join(ICONSET, "icon_%dx%d.png" % (scale, scale)))
    make(scale * 2).save(os.path.join(ICONSET, "icon_%dx%d@2x.png" % (scale, scale)))

out = os.path.join(BUILD, "AppIcon.icns")
subprocess.check_call(["iconutil", "-c", "icns", ICONSET, "-o", out])
print(out)