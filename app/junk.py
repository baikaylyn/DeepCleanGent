"""缓存清理扫描。

和 core.py 的「孤儿残留」扫描是两条独立的流水线：
- 这里只处理已安装应用的可再生成缓存、用户日志与崩溃报告；
- 不碰账号数据、文档、聊天记录；
- 仍然只读扫描，删除由原生外壳统一走废纸篓。

判定规则参考 Pearcleaner / Mole / 腾讯柠檬 / BleachBit 的实际做法：
1. `~/Library/Caches/<app>` 是应用自己的缓存根，整体可再生；
2. Application Support 里的浏览器/Electron profile 只清叶子目录
   （Cache、Code Cache、GPUCache、Dawn*、GrShaderCache、CachedData），
   绝不递归整个 profile —— 那里混着 IndexedDB、Cookies、聊天库；
3. 应用在运行、或目录里存在 SingletonLock/lock 文件时，跳过并降级为需确认；
4. 默认勾选：安全项 + 未运行 + 单项 >= 10MB。
"""

from __future__ import annotations

import glob
import json
import os
import re
import time
from typing import Optional

import core

HOME = core.HOME
DAY = 86400
MIN_CACHE_BYTES = 10 * 1024 * 1024      # 默认勾选门槛
MIN_LIST_CACHE = 1024 * 1024           # 小于 1MB 的缓存不展示
MIN_LIST_LOG = 100 * 1024              # 小于 100KB 的日志不展示
SIZE_CAP = 120_000                     # 单个目录最多统计这么多文件，避免卡住

# 规则版本：改了扫描规则就 +1，原生侧发现缓存版本不一致会重扫，
# 避免用户升级后还在看旧规则的列表。
RULES_VERSION = 7

WHITELIST_PATH = os.path.join(
    HOME, "Library/Application Support/ClearGent/whitelist.json")

# 纯再生数据的叶子目录：删掉只会让应用下次重新生成
SAFE_LEAVES = {
    "Cache", "Cache_Data", "CacheStorage", "Code Cache", "CachedData",
    "GPUCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache",
    "DawnWebGPU", "GrShaderCache", "ShaderCache", "CachedExtensions",
    "component_crx_cache", "AutofillAiModelCache",
}

# 可清但可能含未发送附件/离线数据，需要用户确认
CONFIRM_LEAVES = {"blob_storage"}

# 叶子目录的准确解释：(类型, 这是什么, 为什么能删)
LEAF_INFO = {
    "CacheStorage": (
        "网站离线缓存（Service Worker）",
        "保存网页应用的离线资源与接口响应（Service Worker CacheStorage），"
        "让对应的网页或扩展在断网时也能打开。",
        "删除只会让这些网页下次联网时重新下载缓存；不影响密码、收藏、历史记录和登录状态。"),
    "DawnWebGPUCache": (
        "WebGPU 图形着色器缓存",
        "浏览器 WebGPU / Dawn 渲染管线编译出的着色器缓存，用来加速网页里的 3D、视频和图形效果。",
        "可以删；下次打开用到 WebGPU 的网页时会重新生成，首次加载可能略慢，不影响账号和网页数据。"),
    "DawnCache": (
        "GPU 图形缓存",
        "Chromium 的 Dawn 图形层生成的渲染缓存，用于加速网页图形绘制。",
        "可以删；下次渲染时会自动重建，不影响账号、密码和网页数据。"),
    "GPUCache": (
        "GPU 着色器缓存",
        "浏览器 GPU 进程编译网页着色器产生的缓存，用于减少重复编译、加快页面渲染。",
        "可以删；下次访问相同页面会自动重建，首次略慢，不影响登录和浏览数据。"),
    "GrShaderCache": (
        "Skia 图形着色器缓存",
        "浏览器 Skia 图形引擎的着色器缓存，用来加速界面和网页绘制。",
        "可以删；下次启动会自动重建，不影响任何设置和登录状态。"),
    "ShaderCache": (
        "着色器缓存",
        "图形渲染用的着色器编译缓存，可加快页面和 3D 内容加载。",
        "可以删；下次需要时会重新编译，不影响账号与网页数据。"),
    "Code Cache": (
        "JavaScript 编译缓存",
        "浏览器把访问过的网页脚本编译后的字节码缓存，用来加快再次打开网页的速度。",
        "可以删；下次访问网页会重新编译脚本，不影响登录、收藏和历史记录。"),
    "Cache": (
        "网页磁盘缓存",
        "浏览器保存的已访问网页资源缓存（图片、样式、脚本等），用于离线打开和加速加载。",
        "可以删；下次访问网页会重新下载，不影响密码、收藏、历史记录和登录状态。"),
    "Cache_Data": (
        "网页磁盘缓存",
        "浏览器网页资源缓存的数据文件（Cache_Data），内容与 Cache 同类。",
        "可以删；下次访问网页会重新下载，不影响密码、收藏、历史记录和登录状态。"),
    "CachedData": (
        "JavaScript 编译缓存",
        "浏览器缓存的脚本编译结果，用于加速网页加载。",
        "可以删；下次访问网页会自动重新生成，不影响账号和网页数据。"),
    "CachedExtensions": (
        "扩展资源缓存",
        "已安装浏览器扩展的临时资源缓存。",
        "可以删；扩展下次加载时会重新生成，不会卸载扩展或丢失扩展设置。"),
    "component_crx_cache": (
        "浏览器组件更新缓存",
        "Chromium 浏览器组件（如 Widevine、优化指南）的安装包缓存。",
        "可以删；浏览器需要时会自动重新下载，不影响已安装的浏览器组件。"),
    "AutofillAiModelCache": (
        "自动填充模型缓存",
        "浏览器本地自动填充 / AI 功能使用的模型缓存。",
        "可以删；需要时会重新生成或下载，不影响已保存的密码和表单数据。"),
    "blob_storage": (
        "网页 Blob 临时文件",
        "网页上传 / 下载时写入的临时二进制数据，可能包含尚未发送的附件或未保存的草稿。",
        "需确认：如果最近有网页表单或上传没完成，建议先保留；否则可以清理。"),
}


def _gradle_attribution():
    """从 ~/.gradle/daemon 日志里找出实际发起构建的项目路径与时间。

    返回 (what, why) 或 None。用于把「Gradle 下载的缓存」具体说清
    是哪次、哪个项目/软件构建时下载的，而不是泛泛说一句构建工具。
    """
    root = os.path.join(HOME, ".gradle", "daemon")
    logs = glob.glob(os.path.join(root, "*", "*.log"))
    builds = {}
    for log_path in logs:
        try:
            stamp = os.path.getmtime(log_path)
            last_dir = ""
            with open(log_path, "r", errors="ignore") as fh:
                for line in fh:
                    m = re.search(r"currentDir=([^,}\]]+)", line)
                    if m:
                        last_dir = m.group(1).strip()
        except OSError:
            continue
        if last_dir:
            builds[last_dir] = max(builds.get(last_dir, 0.0), stamp)
    if not builds:
        return None
    ordered = sorted(builds.items(), key=lambda kv: -kv[1])[:2]
    parts = []
    names = []
    for build_dir, stamp in ordered:
        rel = os.path.relpath(build_dir, HOME) if build_dir.startswith(HOME) else build_dir
        segs = rel.split(os.sep)
        if len(segs) >= 3 and segs[0] == "开发台":
            label = segs[1]
        elif len(segs) >= 2:
            label = segs[-2] if os.path.basename(build_dir.rstrip("/")) in ("app", "android") else os.path.basename(build_dir.rstrip("/"))
        else:
            label = os.path.basename(build_dir.rstrip("/")) or build_dir
        names.append(label)
        date = time.strftime("%Y-%m-%d", time.localtime(stamp))
        gone = "" if os.path.isdir(build_dir) else "，该目录现已不存在"
        parts.append("%s 在构建「%s」安卓项目（%s%s）时" % (date, label, build_dir, gone))
    plugin_dir = os.path.join(HOME, ".gradle", "caches", "modules-2",
                              "files-2.1", "com.android.tools.build")
    kind = "安卓构建依赖缓存" if os.path.isdir(plugin_dir) else "Java/Kotlin 构建依赖缓存"
    names_text = "、".join(dict.fromkeys(names))
    what = ("Gradle 下载的%s（~/.gradle/caches），包含 Android Gradle 插件、Maven 库、插件 JAR 和编译中间产物，"
            "不是项目源码。本机 Gradle 构建日志显示，它是 %s下载并使用的；属于「%s」这个项目的构建记录，"
            "不是豆包办公或 WorkBuddy 下载的。" % (kind, "；".join(parts), names_text))
    why = ("可以删；你如果已经不再构建「%s」这个项目，删掉就能腾出空间。"
           "以后再用 Android Studio / Gradle 构建它时，会重新联网下载这些依赖，首次构建会明显变慢；不默认勾选。"
           % names_text)
    return what, why

# 隐藏目录白名单的逐项解释
HIDDEN_INFO = {
    ".gradle/caches": (
        "Gradle 依赖缓存",
        "Gradle 下载的构建依赖缓存（~/.gradle/caches），包含 Maven 库、插件 JAR 和编译中间产物，不是项目源码。",
        "可以删，但下次构建 Java / Android 项目时 Gradle 会重新联网下载依赖，首次构建会明显变慢；不默认勾选。"),
    ".npm/_cacache": (
        "npm 下载缓存",
        "npm 安装依赖时下载的包缓存（~/.npm/_cacache），只是加速重复安装，不是项目文件。",
        "可以删，下次 npm install 会重新下载依赖，需要联网；不影响已安装的 node_modules 和项目源码。"),
    ".cache/huggingface": (
        "HuggingFace 模型缓存",
        "Python 的 HuggingFace 库下载的预训练模型权重缓存（~/.cache/huggingface），通常体积很大。",
        "可以删，但下次用相关模型时会重新下载权重（可能需要联网很久）；如果常用这些模型建议保留。"),
    ".cache/babeldoc": (
        "babeldoc 文档翻译缓存",
        "PDF 文档翻译工具 babeldoc 的中间结果缓存，用于避免重复解析和翻译。",
        "可以删，下次翻译文档会重新计算，不影响原文档和译文输出。"),
    "Library/Arduino15/staging": (
        "Arduino 下载暂存",
        "Arduino IDE 下载开发板工具链和库时的临时解压目录。",
        "可以删，不影响已安装的 Arduino 开发板和库。"),
    "Library/Arduino15/tmp": (
        "Arduino 临时文件",
        "Arduino IDE 构建和上传草图时的临时目录。",
        "可以删，下次编译或上传时会重新生成。"),
}

# 特定应用的已知大体积可清位置（只列确认过用途的，路径相对 $HOME）
# (相对路径, 展示名, 风险, 这是什么, 为什么能清)
APP_SPECIFIC_CACHES = [
    ("Library/Application Support/DoubaoWork/update/unpack.noindex",
     "豆包办公 · 旧更新解包目录", "caution",
     "豆包办公自动更新时把安装包解压在这里（升级用的临时目录），不是聊天记录、文档或工作区。",
     "确认豆包办公已完成更新、当前没有在升级时就可以清理，不影响登录状态、聊天记录和文档；"
     "下次更新时会重新解压。不默认勾选，避免 updater 正在使用时被删除。"),
    ("Library/Application Support/DoubaoWork/update/update_download",
     "豆包办公 · 更新安装包缓存", "caution",
     "已经下载好的豆包办公更新安装包（update_download），安装完成后一般不再需要。",
     "如果已经升级到最新版可以清理；如果正准备升级，删掉后需要重新联网下载。"
     "不影响账号、聊天记录和文档。不默认勾选。"),
    ("Library/Application Support/DoubaoWork/ClipboardTemp",
     "豆包办公 · 剪贴板临时文件", "caution",
     "豆包办公在复制、粘贴和截图时产生的临时文件（ClipboardTemp）。",
     "清理不会影响已有文档和聊天记录；如果最近还准备粘贴某个大文件，建议先保留。不默认勾选。"),
    (".workbuddy/logs", "WorkBuddy · 运行日志", "caution",
     "WorkBuddy 按日期存放的运行日志（~/.workbuddy/logs），用于排查问题。",
     "只删运行日志，不含工作区、任务记录、插件或登录状态；删除不影响功能，需要时应用会重新生成。不默认勾选。"),
    (".workbuddy/traces", "WorkBuddy · 运行轨迹", "caution",
     "WorkBuddy 记录任务执行过程的轨迹文件（~/.workbuddy/traces），用于回溯和调试。",
     "只是运行过程记录，不含项目源码和工作成果；删除不影响任务历史与设置。不默认勾选。"),
    (".workbuddy-ai/logs", "WorkBuddy AI · 运行日志", "caution",
     "WorkBuddy AI 按日期存放的运行日志（~/.workbuddy-ai/logs）。",
     "只删运行日志，不含工作区、项目数据、插件和登录状态；删除不影响功能。不默认勾选。"),
    (".workbuddy-ai/traces", "WorkBuddy AI · 运行轨迹", "caution",
     "WorkBuddy AI 记录任务执行过程的轨迹文件（~/.workbuddy-ai/traces）。",
     "只是运行过程记录，不含项目源码和工作成果；删除不影响任务历史和设置。不默认勾选。"),
]

# 一旦命中就不进入任何递归：登录态、离线数据库、聊天记录、配置
FORBIDDEN_NAMES = {
    "IndexedDB", "Local Storage", "Session Storage", "Cookies",
    "Cookies-journal", "databases", "Local State", "Preferences",
    "Secure Preferences", "Login Data", "Login Data For Account",
    "WebStorage", "ScriptCache", "User", "globalStorage", "Bookmarks",
    "Network", "History", "Top Sites", "Favicons", "Extensions",
    "Extension State", "Extension Rules", "Sync Data", "Sessions",
}

# 系统缓存前缀，一律不碰
CACHE_SKIP_NAMES = {"metadata", "cloudkit", "familycircled", "com.apple"}

# 厂商目录 → (展示名, 应用在跑的判定用 bundle id)。
# 这些目录名匹配不到 bundle id，需要显式映射，避免整块跳过。
VENDOR_CACHE_PATHS = [
    ("Google/Chrome", "Chrome", "com.google.Chrome"),
    ("Microsoft Edge", "Microsoft Edge", "com.microsoft.edgemac"),
    ("Trae CN", "Trae", "cn.trae.app"),
    ("Visual Studio Code", "Visual Studio Code", "com.microsoft.VSCode"),
    ("Homebrew", "Homebrew", ""),
    ("pip", "pip", ""),
]
# 注：Microsoft Edge-headless 的目录实际在 Application Support 而不是 ~/Library/Caches，
# 写在这张表里永远不命中，已移除；它由下面的 Application Support 通用叶子扫描覆盖。

# Application Support 下的 profile：只清这些叶子目录
PROFILE_RULES = [
    # (相对路径, 展示名, bundle id, 是否按 profile 子目录展开)
    ("Microsoft Edge", "Microsoft Edge", "com.microsoft.edgemac", True),
    ("Google/Chrome", "Chrome", "com.google.Chrome", True),
    ("BraveSoftware/Brave-Browser", "Brave", "com.brave.Browser", True),
    ("Trae CN", "Trae", "cn.trae.app", False),
    ("Code", "Visual Studio Code", "com.microsoft.VSCode", False),
    ("Slack", "Slack", "com.tinyspeck.slackmacgap", False),
    ("discord", "Discord", "com.hnc.Discord", False),
    ("Feishu", "飞书", "com.bytedance.feishu", False),
    ("Lark", "飞书", "com.bytedance.feishu", False),
]

# 开发工具缓存：安全但会触发重新下载/构建
DEV_CACHES = [
    ("Library/Developer/Xcode/DerivedData", "Xcode 构建缓存", "safe"),
    ("Library/Developer/Xcode/iOS DeviceSupport", "iOS 设备支持文件", "safe"),
    ("Library/Developer/Xcode/Archives", "Xcode 归档", "caution"),
]

# ---------------------------------------------------------------- 隐藏目录与临时目录白名单
#
# 主目录下以 . 开头的缓存、以及系统临时目录里的安装包，之前完全扫不到。
# 只列明确认识的位置（白名单），不递归整棵隐藏目录树；默认不勾选（caution），
# 让用户自己确认。新增已知位置就往这张表里加一行。
HOME_HIDDEN_CACHES = [
    # (相对 $HOME 路径, 展示名, 风险)
    (".unicom_monitor/trash", "旧版构建回收站（WebGent）", "safe"),
    (".npm/_cacache", "npm 下载缓存", "safe"),
    (".gradle/caches", "Gradle 依赖缓存", "caution"),
    (".cache/babeldoc", "babeldoc 缓存", "safe"),
    (".cache/huggingface", "HuggingFace 模型缓存", "caution"),
    ("Library/Arduino15/staging", "Arduino 下载暂存", "safe"),
    ("Library/Arduino15/tmp", "Arduino 临时文件", "safe"),
]

# 系统临时目录里按前缀认的安装包/解包残渣（只在超过 1 天没动时列出）
TMP_PREFIXES = ("pip-unpack-", "pip-build-", "pip-install-", "com.microsoft.")
TMP_MIN_AGE_DAYS = 1

# Application Support 下的有界自动发现：
# 对已安装应用的数据目录向下最多走 3 层，只认已知可清叶子名与超大日志目录。
APP_SUPPORT_MAX_DEPTH = 3
APP_LOG_DIR_NAMES = {"log", "logs"}
APP_LOG_MIN_BYTES = 100 * 1024 * 1024


def _human(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return ("%d %s" % (v, unit)) if unit == "B" else ("%.1f %s" % (v, unit))
        v /= 1024.0
    return "%.1f TB" % v


def _size_capped(path: str, cap: int = SIZE_CAP):
    """返回 (体积, 是否因上限而截断)。目录要逐层走，attributes 只给目录自身大小。"""
    if not os.path.isdir(path):
        try:
            return core._file_size(path), False
        except OSError:
            return 0, False
    total = 0
    count = 0
    for root, _dirs, files in os.walk(path, onerror=lambda e: None):
        for name in files:
            count += 1
            if count > cap:
                return total, True
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total, False


def load_whitelist():
    try:
        with open(WHITELIST_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [p for p in data if isinstance(p, str) and p.strip()]


def _whitelisted(path: str, entries) -> bool:
    for p in entries:
        base = p.rstrip("/")
        if path == base or path.startswith(base + "/"):
            return True
    return False


def _running_sets():
    raw_ids = os.environ.get("AGENTCLEAR_RUNNING_BUNDLE_IDS", "")
    raw_names = os.environ.get("AGENTCLEAR_RUNNING_NAMES", "")
    bids = {s.strip().lower() for s in raw_ids.split(",") if s.strip()}
    names = {s.strip().lower() for s in raw_names.split(",") if s.strip()}
    return bids, names


def _is_running(ident: str, app: Optional[str], installed: core.InstalledApps,
                bids, names) -> bool:
    low = (ident or "").lower()
    app_low = (app or "").lower()
    if low and (low in bids or app_low in names):
        return True
    for bid in bids:
        if low == bid or low.startswith(bid + ".") or bid.startswith(low + "."):
            return True
    mapped = installed.display_for(ident) if ident else None
    if mapped and mapped.lower() in names:
        return True
    return False


def _has_lock(path: str) -> bool:
    """Chromium/Electron 用 SingletonLock 标记实例，存在即说明可能仍在跑。"""
    try:
        names = os.listdir(path)
    except OSError:
        return False
    for n in names:
        if n in ("SingletonLock", "SingletonSocket", "lockfile", "LOCK"):
            return True
        if n.endswith(".lock") and not n.startswith("."):
            return True
    return False


def _children_preview(path: str, limit: int = 4):
    try:
        names = sorted(os.listdir(path))
    except OSError:
        return []
    names = [n for n in names if not n.startswith(".")]
    out = names[:limit]
    if len(names) > limit:
        out.append("等 %d 项" % len(names))
    return out


def _make_item(name, path, category, kind, location, location_short,
               app, ident, installed, bids, names, risk_hint="safe",
               what_hint=None, why_hint=None):
    size, approx = _size_capped(path)
    mtime = core.mtime_of(path) or 0
    age_days = int(max(0, (time.time() - mtime) / DAY)) if mtime else 9999
    running = _is_running(ident, app, installed, bids, names) or _has_lock(path)

    risk = "caution" if (running or risk_hint == "caution") else "safe"
    if category == "log":
        default = (risk == "safe" and not running and age_days >= 7
                   and size >= MIN_LIST_LOG)
    else:
        default = risk == "safe" and not running and size >= MIN_CACHE_BYTES

    shown_app = app or ident
    if what_hint:
        what = what_hint
    elif category == "cache":
        what = ("这是「%s」的%s缓存目录，存放运行时可再生的临时数据。"
                % (shown_app, kind))
    else:
        what = ("这是「%s」写入的%s，用于记录运行过程和排查问题。"
                % (shown_app, kind))

    if why_hint:
        why = why_hint
    elif category == "cache":
        why = ("删除后应用会在下次使用时自动重建，不会删除账号、设置、"
               "聊天记录或文档；首次打开可能慢 1–3 秒。")
    else:
        why = "只删运行日志，不影响功能与账号数据；如果近期需要反馈问题，建议先保留。"

    if running:
        why += " 该应用当前可能仍在运行（或被后台进程占用），建议退出后再清理。"

    return {
        "name": name,
        "path": path,
        "sizeBytes": size,
        "sizeApprox": approx,
        "mtime": mtime,
        "risk": risk,
        "kind": kind,
        "category": category,
        "location": location,
        "locationShort": location_short,
        "whatItIs": what,
        "whyLeft": why,
        "confidence": "high",
        "evidence": _children_preview(path),
        "appName": app or "",
        "running": running,
        "ageDays": age_days,
        "defaultSelect": default,
        "mode": "junk",
    }


class JunkState:
    def __init__(self):
        self.items = []
        self.running = False
        self.status = "准备就绪"
        self.progress = 0.0
        self.installed_count = 0
        self.finished_at = None
        self.error = None

    def snapshot(self):
        return {
            "mode": "junk",
            "rulesVersion": RULES_VERSION,
            "running": self.running,
            "status": self.status,
            "progress": self.progress,
            "installedCount": self.installed_count,
            "finishedAt": self.finished_at,
            "error": self.error,
            "count": len(self.items),
            "items": self.items,
        }


def _add(state, item, found, min_size):
    if item["sizeBytes"] < min_size:
        return
    # 同一路径可能被多条规则命中（如 PROFILE_RULES 与通用叶子扫描），只保留先到的一条
    if any(f.get("path") == item.get("path") for f in found):
        return
    found.append(item)
    state.items = sorted(found, key=lambda x: -x["sizeBytes"])


def _scan_cache_roots(state, installed, bids, names, whitelist, found):
    """~/Library/Caches：应用自己的缓存根 + 厂商目录，整体可再生。"""
    base = os.path.join(HOME, "Library/Caches")

    # 先处理显式映射的厂商目录（Google/Chrome 这类嵌套路径）
    vendor_first = {rel.split("/")[0] for rel, _, _ in VENDOR_CACHE_PATHS}
    for rel, app, ident in VENDOR_CACHE_PATHS:
        path = os.path.join(base, rel)
        if not os.path.isdir(path) or os.path.islink(path):
            continue
        if _whitelisted(path, whitelist):
            continue
        state.status = "正在检查缓存：%s…" % rel
        rel_path = "~/Library/Caches/" + rel
        what_hint = ("「%s」的缓存根目录（%s），存放应用运行时的图片、网页资源和临时文件；"
                     "账号、设置和文档不在这里。" % (app, rel_path))
        why_hint = "可以清理，应用下次运行会自动重建缓存，不影响登录状态和文档；首次打开可能慢 1–3 秒。"
        _add(state, _make_item(rel, path, "cache", "应用缓存", "junkCaches",
                               "应用缓存", app, ident or rel, installed,
                               bids, names, what_hint=what_hint,
                               why_hint=why_hint), found, MIN_LIST_CACHE)

    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return
    total = max(1, len(entries))
    for index, entry in enumerate(entries):
        path = os.path.join(base, entry)
        if entry.startswith(".") or os.path.islink(path) or not os.path.isdir(path):
            continue
        if entry.lower() in CACHE_SKIP_NAMES or core._is_system(entry):
            continue
        if _whitelisted(path, whitelist) or entry in vendor_first:
            continue

        state.status = "正在检查缓存：%s…" % entry
        if _known_bundle_dir(entry, installed):
            app = installed.display_for(entry) or entry
            # 目录名是 bundle id（如 com.netease.uuremote.server）时，标题用可读应用名
            label = entry if entry.lower() == app.lower() else "%s · 服务缓存" % app
            rel_path = "~/Library/Caches/" + entry
            what_hint = ("「%s」的缓存根目录（%s），存放应用运行时的图片、网页资源和临时文件；"
                         "账号、设置和文档不在这里。" % (app, rel_path))
            why_hint = "可以清理，应用下次运行会自动重建缓存，不影响登录状态和文档；首次打开可能慢 1–3 秒。"
            _add(state, _make_item(label, path, "cache", "应用缓存", "junkCaches",
                                   "应用缓存", app, entry, installed, bids, names,
                                   what_hint=what_hint, why_hint=why_hint),
                 found, MIN_LIST_CACHE)
        state.progress = 0.05 + 0.35 * (index + 1) / total


def _known_bundle_dir(entry: str, installed: core.InstalledApps) -> bool:
    low = entry.lower()
    if low in installed.bundle_ids:
        return True
    if any(low.startswith(bid + ".") for bid in installed.bundle_ids):
        return True
    # 目录名是产品名、bundle id 却是另一套的情况（如 DoubaoWork ↔ com.work.pc.doubao）
    if installed.display_for(entry):
        return True
    return False


def _scan_profiles(state, installed, bids, names, whitelist, found):
    """Application Support 里的浏览器/Electron profile：只清叶子目录。"""
    support = os.path.join(HOME, "Library/Application Support")
    total = len(PROFILE_RULES) or 1
    for index, (rel, app, ident, expand) in enumerate(PROFILE_RULES):
        root = os.path.join(support, rel)
        if not os.path.isdir(root) or _whitelisted(root, whitelist):
            continue
        state.status = "正在检查 %s 的缓存子目录…" % app

        roots = [root]
        if expand:
            try:
                subs = sorted(os.listdir(root))
            except OSError:
                subs = []
            roots = [os.path.join(root, s) for s in subs
                     if s == "Default" or s.startswith("Profile")]
            if not roots:
                roots = [root]

        for profile in roots:
            if not os.path.isdir(profile):
                continue
            for leaf in sorted(SAFE_LEAVES | CONFIRM_LEAVES):
                path = os.path.join(profile, leaf)
                if not os.path.isdir(path) or os.path.islink(path):
                    continue
                if _whitelisted(path, whitelist):
                    continue
                # Service Worker 只允许 CacheStorage 叶子，绝不整目录
                risk = "caution" if leaf in CONFIRM_LEAVES else "safe"
                info = LEAF_INFO.get(leaf, ("缓存", "应用缓存目录。", "删除后会重新生成。"))
                kind, what_detail, why_detail = info
                base = os.path.basename(profile)
                pname = "默认配置" if base == "Default" else base.replace("Profile ", "配置文件 ")
                label = "%s · %s · %s" % (app, pname, leaf)
                what_hint = "这是「%s」%s 里的%s。%s" % (app, pname, kind, what_detail)
                item = _make_item(label, path, "cache", kind, "junkProfiles",
                                  "应用缓存", app, ident, installed, bids,
                                  names, risk_hint=risk, what_hint=what_hint,
                                  why_hint=why_detail)
                _add(state, item, found, MIN_LIST_CACHE)

            # Service Worker 整目录含 ScriptCache/Database，只清 CacheStorage 叶子
            sw = os.path.join(profile, "Service Worker", "CacheStorage")
            if os.path.isdir(sw) and not os.path.islink(sw) \
                    and not _whitelisted(sw, whitelist):
                base = os.path.basename(profile)
                pname = "默认配置" if base == "Default" else base.replace("Profile ", "配置文件 ")
                info = LEAF_INFO["CacheStorage"]
                label = "%s · %s · CacheStorage" % (app, pname)
                what_hint = "这是「%s」%s 里的%s。%s" % (app, pname, info[0], info[1])
                item = _make_item(label, sw, "cache", info[0], "junkProfiles",
                                  "应用缓存", app, ident, installed, bids, names,
                                  risk_hint="caution", what_hint=what_hint,
                                  why_hint=info[2])
                _add(state, item, found, MIN_LIST_CACHE)
        state.progress = 0.40 + 0.30 * (index + 1) / total


def _scan_dev(state, installed, bids, names, whitelist, found):
    total = len(DEV_CACHES) or 1
    for index, (rel, kind, risk) in enumerate(DEV_CACHES):
        path = os.path.join(HOME, rel)
        if not os.path.isdir(path) or os.path.islink(path):
            continue
        if _whitelisted(path, whitelist):
            continue
        state.status = "正在检查 %s…" % kind
        item = _make_item(os.path.basename(path), path, "cache", kind,
                          "junkDev", "开发缓存", "Xcode", "com.apple.dt.Xcode",
                          installed, bids, names, risk_hint=risk)
        if risk == "caution":
            item["whyLeft"] = ("归档含调试符号（dSYM），删掉后历史版本的崩溃报告"
                               "无法还原符号；确认不再排查旧版本问题时再清理。")
        _add(state, item, found, MIN_LIST_CACHE)
        state.progress = 0.70 + 0.10 * (index + 1) / total


def _scan_logs(state, installed, bids, names, whitelist, found):
    base = os.path.join(HOME, "Library/Logs")
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return
    total = max(1, len(entries))
    for index, entry in enumerate(entries):
        if entry.startswith(".") or entry == "DiagnosticReports":
            continue
        path = os.path.join(base, entry)
        if os.path.islink(path):
            continue
        if core._is_system(entry) or _whitelisted(path, whitelist):
            continue
        app = installed.display_for(entry) or os.path.splitext(entry)[0]
        item = _make_item(entry, path, "log", "应用日志", "junkLogs", "日志",
                          app, entry, installed, bids, names)
        _add(state, item, found, MIN_LIST_LOG)
        state.status = "正在检查日志：%s…" % entry
        state.progress = 0.80 + 0.10 * (index + 1) / total


def _scan_crashes(state, installed, bids, names, whitelist, found):
    base = os.path.join(HOME, "Library/Logs/DiagnosticReports")
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return
    total = max(1, len(entries))
    for index, entry in enumerate(entries):
        if entry.startswith("."):
            continue
        path = os.path.join(base, entry)
        if os.path.islink(path) or _whitelisted(path, whitelist):
            continue
        app = installed.display_for(entry) or entry
        item = _make_item(entry, path, "crash", "崩溃报告", "junkCrashes",
                          "崩溃报告", app, entry, installed, bids, names)
        _add(state, item, found, MIN_LIST_LOG)
        state.status = "正在检查崩溃报告…"
        state.progress = 0.90 + 0.10 * (index + 1) / total


def _walk_app_leaves(state, path, label, depth, app, ident, installed, bids, names,
                     whitelist, found):
    """在某个应用的数据目录里有界递归，只收已知可清叶子与超大日志目录。"""
    try:
        children = sorted(os.listdir(path))
    except OSError:
        return
    for child in children:
        if child.startswith(".") or child in FORBIDDEN_NAMES:
            continue
        cpath = os.path.join(path, child)
        if os.path.islink(cpath) or not os.path.isdir(cpath):
            continue
        if _whitelisted(cpath, whitelist):
            continue
        low = child.lower()
        if child in SAFE_LEAVES or child in CONFIRM_LEAVES:
            risk = "caution" if child in CONFIRM_LEAVES else "safe"
            info = LEAF_INFO.get(child, ("缓存", "应用缓存目录。", "删除后会重新生成。"))
            kind, what_detail, why_detail = info
            rel = cpath
            try:
                rel = "~/" + os.path.relpath(cpath, HOME)
            except Exception:
                pass
            what_hint = "这是「%s」的%s（%s）。%s" % (app, kind, rel, what_detail)
            item = _make_item("%s · %s" % (label, child), cpath, "cache",
                              kind, "junkAppSupport", "应用数据",
                              app, ident, installed, bids, names, risk_hint=risk,
                              what_hint=what_hint, why_hint=why_detail)
            _add(state, item, found, MIN_LIST_CACHE)
            continue
        if low in APP_LOG_DIR_NAMES and depth <= 2:
            size, _approx = _size_capped(cpath)
            if size >= APP_LOG_MIN_BYTES:
                rel = cpath
                try:
                    rel = "~/" + os.path.relpath(cpath, HOME)
                except Exception:
                    pass
                files = [f for f in _children_preview(cpath, 4) if not f.startswith("等 ")]
                preview = "、".join(files) if files else "日志文件"
                what_hint = ("这是「%s」的运行日志目录（%s），里面包含 %s 等日志和诊断文件，"
                             "目前共 %s。" % (app, rel, preview, _human(size)))
                why_hint = ("日志只记录运行过程，不包含聊天记录、文档和账号数据；删除后不影响功能，"
                            "应用需要时会重新创建。若近期要反馈问题建议先保留；不默认勾选。")
                item = _make_item("%s · %s" % (label, child), cpath, "log",
                                  "应用日志", "junkAppSupport", "应用数据",
                                  app, ident, installed, bids, names,
                                  risk_hint="caution", what_hint=what_hint,
                                  why_hint=why_hint)
                _add(state, item, found, MIN_LIST_CACHE)
            continue
        if depth < APP_SUPPORT_MAX_DEPTH:
            _walk_app_leaves(state, cpath, label, depth + 1, app, ident,
                             installed, bids, names, whitelist, found)


def _scan_app_support_leaves(state, installed, bids, names, whitelist, found):
    """Application Support：已安装应用的数据目录里，自动发现可清缓存叶子与超大日志目录。

    之前只硬编码了 9 条 PROFILE_RULES，豆包 / 微信开发者工具这类应用的内置缓存
    完全扫不到。这里改成按已安装应用自动发现：只认已知叶子名，深度 ≤ 3，
    不跟随软链，FORBIDDEN_NAMES 一律跳过（登录态、数据库、聊天记录不动）。
    """
    support = os.path.join(HOME, "Library/Application Support")
    try:
        entries = sorted(os.listdir(support))
    except OSError:
        return
    total = max(1, len(entries))
    for index, entry in enumerate(entries):
        if entry.startswith(".") or entry.lower() in CACHE_SKIP_NAMES \
                or core._is_system(entry):
            continue
        root = os.path.join(support, entry)
        if os.path.islink(root) or not os.path.isdir(root):
            continue
        if _whitelisted(root, whitelist):
            continue
        if not _known_bundle_dir(entry, installed):
            continue
        app = installed.display_for(entry) or entry
        state.status = "正在检查 %s 的应用数据…" % app
        _walk_app_leaves(state, root, entry, 1, app, entry, installed, bids,
                         names, whitelist, found)
        state.progress = 0.70 + 0.10 * (index + 1) / total


def _scan_home_hidden(state, installed, bids, names, whitelist, found):
    """主目录下已知的隐藏缓存/回收站位置（白名单，不递归整棵隐藏目录树）。"""
    for rel, label, risk in HOME_HIDDEN_CACHES:
        path = os.path.join(HOME, rel)
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        if _whitelisted(path, whitelist):
            continue
        state.status = "正在检查 %s…" % label
        info = HIDDEN_INFO.get(rel)
        if info:
            kind, what_detail, why_detail = info
            if rel == ".gradle/caches":
                attributed = _gradle_attribution()
                if attributed:
                    what_detail, why_detail = attributed
        else:
            kind = "隐藏目录缓存"
            what_detail = "位于隐藏目录 ~/%s 的缓存目录。" % rel
            why_detail = "下次使用时需要时重新生成，不会动到项目源码与文档。"
        item = _make_item(label, path, "cache", kind, "junkHidden",
                          "隐藏目录", label, os.path.basename(path),
                          installed, bids, names, risk_hint=risk,
                          what_hint=what_detail, why_hint=why_detail)
        _add(state, item, found, MIN_LIST_CACHE)


def _scan_tmp(state, installed, bids, names, whitelist, found):
    """系统临时目录里的旧安装包/解包残渣（只认前缀，且超过 1 天未修改）。"""
    tmp = os.environ.get("TMPDIR") or "/tmp"
    try:
        entries = sorted(os.listdir(tmp))
    except OSError:
        return
    now = time.time()
    for entry in entries:
        if not entry.startswith(TMP_PREFIXES):
            continue
        path = os.path.join(tmp, entry)
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        if _whitelisted(path, whitelist):
            continue
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            continue
        if now - mtime < TMP_MIN_AGE_DAYS * DAY:
            continue
        state.status = "正在检查临时目录：%s…" % entry
        item = _make_item(entry, path, "cache", "临时文件", "junkTmp",
                          "临时目录", entry, entry, installed, bids, names,
                          risk_hint="caution")
        item["whyLeft"] = (
            "系统临时目录里的旧安装包或解包残渣，已超过 1 天没有改动。"
            "删除后不会影响任何已安装应用；不默认勾选。")
        _add(state, item, found, MIN_LIST_CACHE)


def _scan_app_specific(state, installed, bids, names, whitelist, found):
    """特定应用的大体积已知位置（如豆包办公的更新解包目录、日志、剪贴板临时目录）。"""
    for rel, label, risk, what_detail, why_detail in APP_SPECIFIC_CACHES:
        path = os.path.join(HOME, rel)
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        if _whitelisted(path, whitelist):
            continue
        state.status = "正在检查 %s…" % label
        if label.startswith("WorkBuddy AI"):
            app, ident = "WorkBuddy AI", "com.workbuddy.workbuddy-ai"
        elif label.startswith("WorkBuddy"):
            app, ident = "WorkBuddy", "com.tencent.workbuddy.mac"
        else:
            app, ident = "DoubaoWork", "com.work.pc.doubao"
        item = _make_item(label, path, "cache", label, "junkAppSupport",
                          "应用数据", app, ident,
                          installed, bids, names, risk_hint=risk,
                          what_hint=what_detail, why_hint=why_detail)
        item["whatItIs"] = ("%s 路径：~/%s。" % (what_detail, rel))
        _add(state, item, found, MIN_LIST_CACHE)


def run_junk_scan(state: JunkState):
    state.running = True
    state.items = []
    state.progress = 0.0
    state.error = None
    state.status = "正在读取已安装应用…"

    try:
        installed = core.InstalledApps()
        state.installed_count = len(installed.bundle_ids)
        bids, names = _running_sets()
        whitelist = load_whitelist()
        found = []

        state.status = "已找到 %d 个应用，开始扫描缓存…" % state.installed_count
        _scan_cache_roots(state, installed, bids, names, whitelist, found)
        _scan_profiles(state, installed, bids, names, whitelist, found)
        _scan_dev(state, installed, bids, names, whitelist, found)
        _scan_logs(state, installed, bids, names, whitelist, found)
        _scan_crashes(state, installed, bids, names, whitelist, found)
        _scan_app_support_leaves(state, installed, bids, names, whitelist, found)
        _scan_app_specific(state, installed, bids, names, whitelist, found)
        _scan_home_hidden(state, installed, bids, names, whitelist, found)
        _scan_tmp(state, installed, bids, names, whitelist, found)

        state.items = sorted(found, key=lambda x: -x["sizeBytes"])
        state.progress = 1.0
        total_size = sum(i["sizeBytes"] for i in state.items)
        # 这里报「安全项」的总量，而不是只报保守默认勾选那部分：
        # 否则刚生成的日志一项都没预勾时，会显示「可一键清理 0 B」，
        # 但列表里明明有一堆可清的，看着像什么都没扫到。
        safe_size = sum(i["sizeBytes"] for i in state.items if i["risk"] == "safe")
        state.status = "扫描完成：%d 项，安全项 %s / 共 %s" % (
            len(state.items), _human(safe_size), _human(total_size))
        state.finished_at = time.time()
    except Exception as exc:  # noqa: BLE001
        state.error = str(exc)
        state.status = "扫描出错：%s" % exc
    finally:
        state.running = False


if __name__ == "__main__":
    st = JunkState()
    run_junk_scan(st)
    for it in st.items:
        print("%-8s %-8s %8.1fMB  %-38s %s" % (
            it["risk"], "✓" if it["defaultSelect"] else " ",
            it["sizeBytes"] / 1048576, it["name"], it["path"]))
    print("\n共 %d 项" % len(st.items))
