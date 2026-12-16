"""OrphanSweep 核心引擎：残留识别与归因分析。

设计原则：
1. 只读扫描，任何删除动作都必须由 UI 显式确认。
2. 系统组件一律排除，绝不进入候选列表。
3. 每个残留都要能回答三个问题：这是什么、为什么留着、能不能删。
4. 归属判断给置信度：宁可标"无法确认"，也不误导用户删除在用的数据。
"""

from __future__ import annotations

import os
import plistlib
import re
import time

import evidence as local_evidence
from dataclasses import dataclass
from typing import Optional

HOME = os.path.expanduser("~")
RULES_VERSION = 3  # 残留说明/归属推断规则版本：变化后前台打开自动重扫

# ---------------------------------------------------------------- 位置定义


@dataclass(frozen=True)
class Location:
    key: str
    title: str
    short: str
    symbol: str
    rel: str
    file_based: bool = False
    exts: tuple = (".plist",)


LOCATIONS = [
    Location("appSupport", "Application Support", "支持数据", "folder", "Library/Application Support"),
    Location("caches", "Caches", "缓存", "drive", "Library/Caches"),
    Location("preferences", "Preferences", "偏好设置", "slider", "Library/Preferences", True),
    Location("logs", "Logs", "日志", "doc", "Library/Logs"),
    Location("savedState", "Saved Application State", "窗口状态", "window", "Library/Saved Application State"),
    Location("containers", "Containers", "沙盒容器", "box", "Library/Containers"),
    Location("groupContainers", "Group Containers", "共享容器", "stack", "Library/Group Containers"),
    Location("launchAgents", "LaunchAgents", "开机项", "bolt", "Library/LaunchAgents", True),
    # 以下三处是常见残留位置，之前只在卸载模式里覆盖，残留模式漏掉了
    Location("httpStorages", "HTTPStorages", "网络存储", "globe", "Library/HTTPStorages"),
    Location("webkit", "WebKit", "网页数据", "safari", "Library/WebKit"),
    Location("cookies", "Cookies", "Cookie", "cookie", "Library/Cookies", True, (".binarycookies",)),
]

LOCATION_MAP = {l.key: l for l in LOCATIONS}

# ---------------------------------------------------------------- 知识库

SDKS = [
    ("com.google.gmp", "Google 测量组件",
     "Google Analytics for Firebase 的本地测量数据库，记录安装事件与使用统计。",
     "由某个集成 Google 统计 SDK 的应用创建。数据以独立 bundle ID 存放，宿主应用卸载时不会通知它清理。"),
    ("com.google", "Google 组件数据",
     "Google 系应用的更新器与统计组件残留数据。",
     "Google 的更新/统计组件以独立进程运行，卸载主应用后这些后台组件的数据目录会留在原处。"),
    ("com.firebase", "Firebase SDK",
     "Firebase 的安装标识与配置缓存，用于分析、崩溃上报或远程配置。",
     "第三方 SDK 使用自己的 bundle ID 存储数据，宿主应用卸载时 SDK 无法自我清理。"),
    ("com.amplitude", "Amplitude 分析 SDK",
     "用户行为分析 SDK 的本地存储，包含设备标识、会话历史与事件队列。",
     "SDK 独立存储是常见做法，卸载宿主应用不会触发 SDK 的数据清理逻辑。"),
    ("com.telemetrydeck", "TelemetryDeck SDK",
     "匿名遥测 SDK 的配置与设备标识。",
     "遥测 SDK 以独立标识落盘，应用卸载后无人回收。"),
    ("com.microsoft.appcenter", "App Center SDK",
     "微软 App Center 的崩溃日志与分析数据库。",
     "SDK 数据独立于宿主应用存储，卸载时不会一并移除。"),
    ("io.sentry", "Sentry SDK",
     "崩溃上报 SDK 的本地事件队列与缓存。",
     "SDK 独立目录存储，宿主应用卸载后残留。"),
    ("com.github.Electron", "Electron 框架默认数据",
     "Electron 应用的默认数据目录，仅在应用未显式指定名称时产生。",
     "Electron 默认使用 bundle ID 作为数据目录名，卸载应用不会清理该目录。"),
    ("org.chromium", "Chromium 内核数据",
     "Chromium 或基于其内核的浏览器数据。",
     "卸载浏览器后，其偏好设置与缓存目录不会被系统自动移除。"),
    ("org.winehq", "Wine 兼容层",
     "Wine 的全局配置，用于在 macOS 上运行 Windows 程序。",
     "Wine 卸载后不会清理 ~/Library 下的偏好文件。"),
    ("com.kingsoft", "WPS Office",
     "WPS Office 的偏好设置与云服务配置。",
     "WPS 卸载时只移除应用本体，偏好设置文件保留。"),
    ("cn.wps", "WPS 转换组件",
     "WPS 文档格式转换 SDK 的配置。",
     "组件以独立标识存储配置，主程序卸载后残留。"),
    ("com.bjango.istatmenus6", "iStat Menus 6（旧版）",
     "旧版本 iStat Menus 的偏好设置。",
     "版本升级时新版使用新的标识，旧版配置不会被迁移清理。"),
    ("com.tencent.lemon", "腾讯柠檬清理",
     "腾讯柠檬清理的监控与更新数据。",
     "清理工具自身也会留下数据，卸载后不自动移除。"),
]

# 厂商名与产品名的对应关系，用于把"公司名目录"归到实际产品
VENDOR_ALIASES = {
    "premiumsoft": ["navicat"],
    "cybertech": ["navicat"],
    "life115": ["115"],
    "hyperconnect": ["xiaomi", "小米"],
    "微信开发者工具": ["wechatwebdevtools"],
    "wechatwebdevtools": ["微信开发者工具"],
    "kingsoft": ["wps"],
    "prect": ["navicat"],
    "storytaco": [],
}

SYSTEM_PREFIXES = ("com.apple.", "group.com.apple.", "com.apple", "icloud.",
                   "systemgroup.com.apple.", "is.workflow.", "group.is.workflow.")

# 本应用自身产生的数据（含旧名 AgentClear / OrphanSweep 的历史数据），扫描时一律排除
SELF_PREFIXES = ("com.wilkins.cleargent", "cleargent",
                 "com.wilkins.agentclear", "agentclear",
                 "com.wilkins.orphansweep", "orphansweep",
                 # WorkBuddy 汇总文档守护脚本的本地备份，不是应用残留
                 "summaryguard")

SYSTEM_NAMES = {
    # 系统框架与守护进程
    "clouddocs", "addressbook", "callhistorydb", "callhistorytransactions",
    "knowledge", "mobilesync", "syncservices", "fileprovider",
    "differentialprivacy", "animoji", "facetime", "caches",
    "spotlight", "controlcenter", "askpermission", "appplaceholdersyncd",
    "tipsd", "identityservicesd", "contactsd", "stickersd",
    "homeenergyd", "locationaccessstored", "icloudmailagent",
    "diskimages", "crashreporter", "apple", "app store",
    "com.apple.tcc", "com.apple.akd",
    # 系统级服务与缓存
    "geoservices", "passkit", "gamekit", "familycircle", "cloudkit",
    "baseband", "icloud", "icdd", "ms", "networkserviceproxy",
    "askpermissiond", "familycircled", "sentrycrash", "google-heartbeat-storage",
    "assoc_list", "cacheimage", "ilifemediaBrowser", "ilifemediabrowser",
    "privacypreservingmeasurement", "diagnosticreports", "contextstoreagent",
    "passportaccount", "mbuseragent", "sharedfilelistd", "loginwindow",
    "pbs", "diagnostics_agent", "scopedbookmarkagent", "mobilemeaccounts",
    "apmanalyticssuitename", "apmexperimentsuitename", "mpuserdefaultsuitname",
    "wallspace.app", "contrl_ability_cache", "codebuddyextension",
    "com.apple.contextstoreagent", "differentialprivacy",
    # 开发工具链产生的全局数据
    "pip", "node", "typescript", "flutter_engine", "python3", "python3.13",
    "com.apple.python", "homebrew", "npm", "yarn", "pnpm", "cargo", "go-build",
    "sirittsservice", "chrome_crashpad_handler", "crashpad_handler",
    "cloudkit", "gamekit", "familycircle", "passkit", "geoservices",
}

SYSTEM_NAME_PATTERNS = [
    re.compile(r"^com\.apple\."),
    re.compile(r"^(group\.)?systemgroup\."),
]


def sdk_for(name: str):
    n = name.lower()
    best = None
    for prefix, display, what, why in SDKS:
        if n.startswith(prefix):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, display, what, why)
    return best


# ---------------------------------------------------------------- 已装应用索引

STOP_TOKENS = {
    "com", "org", "net", "cn", "io", "app", "apps", "mac", "macos", "ios",
    "pro", "lite", "client", "desktop", "helper", "service", "system",
    "group", "inc", "ltd", "corp", "software", "studio", "team", "official",
}


def _split_tokens(text: str):
    """把 bundle id / 名称拆成有意义的词元"""
    parts = re.split(r"[._\-\s]+", text.lower())
    tokens = set()
    for p in parts:
        if not p:
            continue
        # camelCase 拆分（在已转小写前丢失，这里用原串再拆一次）
        if len(p) >= 4 and p not in STOP_TOKENS:
            tokens.add(p)
    # camelCase
    for chunk in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", text):
        c = chunk.lower()
        if len(c) >= 4 and c not in STOP_TOKENS:
            tokens.add(c)
    return tokens


def _app_info_plists(app_path: str) -> list:
    """返回应用包里可能的 Info.plist：普通 .app、iOS 包，以及 PlayCover 的 Wrapper/*.app 封装。"""
    out = [
        os.path.join(app_path, "Contents", "Info.plist"),
        os.path.join(app_path, "Info.plist"),
    ]
    wrapper = os.path.join(app_path, "Wrapper")
    try:
        for sub in sorted(os.listdir(wrapper)):
            if not sub.endswith(".app"):
                continue
            nested = os.path.join(wrapper, sub)
            out.append(os.path.join(nested, "Info.plist"))
            out.append(os.path.join(nested, "Contents", "Info.plist"))
    except OSError:
        pass
    return out


class InstalledApps:
    def __init__(self):
        self.bundle_ids = set()
        self.names = set()
        self.tokens = set()
        self.apps = []
        self.bundle_names = {}
        self.display_names = {}
        self._collect()

    def _collect(self):
        dirs = [
            "/Applications",
            "/Applications/Utilities",
            "/System/Applications",
            "/System/Applications/Utilities",
            os.path.join(HOME, "Applications"),
        ]
        for d in dirs:
            try:
                entries = os.listdir(d)
            except OSError:
                continue
            for e in entries:
                if not e.endswith(".app"):
                    continue
                data = {}
                for info in _app_info_plists(os.path.join(d, e)):
                    try:
                        with open(info, "rb") as f:
                            cand = plistlib.load(f)
                    except Exception:
                        continue
                    if isinstance(cand, dict) and (cand.get("CFBundleIdentifier") or not data):
                        data = cand
                        if data.get("CFBundleIdentifier"):
                            break
                bid = data.get("CFBundleIdentifier")
                display = data.get("CFBundleDisplayName") or data.get("CFBundleName")
                if isinstance(bid, str):
                    self.bundle_ids.add(bid.lower())
                    self.tokens |= _split_tokens(bid)
                    if isinstance(display, str) and display:
                        self.bundle_names.setdefault(bid.lower(), display)
                for key in ("CFBundleName", "CFBundleDisplayName", "CFBundleExecutable"):
                    v = data.get(key)
                    if isinstance(v, str):
                        self.names.add(v.lower())
                        self.display_names.setdefault(v.lower(), v)
                        self.tokens |= _split_tokens(v)
                plain = e[:-4].lower()
                self.names.add(plain)
                self.display_names.setdefault(plain, e[:-4])
                self.tokens |= _split_tokens(plain)
                self.apps.append(plain)
        self.apps.sort()

    def is_installed(self, candidate: str) -> bool:
        c = candidate.lower().strip()
        if not c:
            return False
        if c in self.bundle_ids or c in self.names:
            return True

        # 反向域名双向包含
        for bid in self.bundle_ids:
            if c.startswith(bid + ".") or bid.startswith(c + "."):
                return True
            if bid.endswith("." + c) or c.endswith("." + bid):
                return True

        # 厂商别名
        norm = re.sub(r"[\s._\-]+", "", c)
        for vendor, products in VENDOR_ALIASES.items():
            if vendor in norm:
                for product in products:
                    if product in self.names or any(product in n for n in self.names):
                        return True

        # 词元匹配：候选名包含某个较长的已装应用词元
        cand_tokens = _split_tokens(c) | {norm}
        for t in cand_tokens:
            if len(t) >= 4 and t in self.tokens:
                return True

        return False

    def related(self, candidate: str) -> Optional[str]:
        """给出最可能的归属应用，仅用于提示，不参与删除判断"""
        c = candidate.lower()
        best = None
        for n in self.names:
            if len(n) < 4:
                continue
            if n in c or c in n:
                if best is None or len(n) > len(best):
                    best = n
        return best

    def display_for(self, candidate: str) -> Optional[str]:
        """把 bundle id / 目录名映射成可读的应用名；匹配不到返回 None"""
        low = candidate.lower().strip()
        if not low:
            return None
        if low in self.bundle_names:
            return self.bundle_names[low]
        if low in self.display_names:
            return self.display_names[low]
        for bid, name in self.bundle_names.items():
            if low.startswith(bid + ".") or bid.startswith(low + "."):
                return name
        return None


# ---------------------------------------------------------------- 体积与时间


def directory_size(path: str, cap: int = 250_000) -> int:
    total = 0
    count = 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        for name in files:
            count += 1
            if count > cap:
                return total
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def mtime_of(path: str) -> Optional[float]:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


# ---------------------------------------------------------------- 候选枚举


def _strip_container_prefix(s: str) -> str:
    if s.lower().startswith("group."):
        s = s[6:]
    parts = s.split(".", 1)
    if len(parts) == 2 and len(parts[0]) == 10 and parts[0].isalnum() and parts[0].upper() == parts[0]:
        return parts[1]
    return s


def _container_identifier(path: str) -> Optional[str]:
    meta = os.path.join(path, ".com.apple.containermanagerd.metadata.plist")
    try:
        with open(meta, "rb") as f:
            data = plistlib.load(f)
    except Exception:
        return None
    for key in ("MCMMetadataIdentifier", "com.apple.application-bundle-identifier"):
        v = data.get(key)
        if isinstance(v, str) and v:
            return v
    return None


def _is_system(name: str) -> bool:
    low = name.lower()
    # 本应用自身的数据（WebKit 缓存等）不属于残留
    if low.startswith(SELF_PREFIXES):
        return True
    if low in SYSTEM_NAMES:
        return True
    if any(low.startswith(p) for p in SYSTEM_PREFIXES):
        return True
    for pat in SYSTEM_NAME_PATTERNS:
        if pat.match(low):
            return True
    return False


def candidates(location: Location, installed: InstalledApps):
    base = os.path.join(HOME, location.rel)
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return []

    out = []
    for entry in entries:
        if entry.startswith("."):
            continue
        full = os.path.join(base, entry)
        is_dir = os.path.isdir(full) and not os.path.islink(full)

        if location.file_based:
            if is_dir:
                continue
            matched = None
            for ext in location.exts:
                if entry.endswith(ext):
                    matched = ext
                    break
            if matched is None:
                continue
        else:
            if not is_dir:
                continue

        ident = entry
        if location.file_based:
            ident = entry[: -len(matched)]

        if location.key == "containers":
            bid = _container_identifier(full)
            if not bid:
                continue
            ident = bid

        if location.key == "groupContainers":
            ident = _strip_container_prefix(ident)

        if _is_system(ident) or _is_system(entry):
            continue
        if installed.is_installed(ident):
            continue

        out.append((ident, full, is_dir))

    return out


# ---------------------------------------------------------------- 归因分析

GAME_MARKERS = {"shadercache", "shader-cache", "shader_cache", "save", "saves",
                "savesdir", "profile", "game-slot", "launcher-settings.json"}


def _deep_markers(path: str, depth: int = 2):
    """向下探测游戏特征（着色器缓存 / 存档）"""
    found = set()
    try:
        level1 = os.listdir(path)
    except OSError:
        return found
    for child in level1:
        cpath = os.path.join(path, child)
        if not os.path.isdir(cpath):
            if child.lower() in GAME_MARKERS:
                found.add(child.lower())
            continue
        if child.lower() in GAME_MARKERS:
            found.add(child.lower())
        if depth <= 1:
            continue
        try:
            for sub in os.listdir(cpath):
                if sub.lower() in GAME_MARKERS:
                    found.add(sub.lower())
        except OSError:
            pass
    return found


def analyze(name: str, path: str, location: Location, is_dir: bool, installed: InstalledApps) -> Optional[dict]:
    size = directory_size(path) if is_dir else _file_size(path)
    mtime = mtime_of(path)
    low = name.lower()

    children = []
    if is_dir:
        try:
            children = os.listdir(path)
        except OSError:
            children = []
    lower_children = {c.lower() for c in children}
    evidence = children[:12]
    is_empty = is_dir and not children

    related = installed.related(name)

    def build(risk, kind, what, why, confidence="high", evidence_list=None):
        return {
            "id": path,
            "name": name,
            "path": path,
            "location": location.key,
            "locationTitle": location.title,
            "locationShort": location.short,
            "sizeBytes": size,
            "mtime": mtime,
            "risk": risk,
            "kind": kind,
            "whatItIs": what,
            "whyLeft": why,
            "confidence": confidence,
            "relatedApp": related,
            "evidence": evidence_list if evidence_list is not None else evidence,
        }

    # 1) 深层游戏特征（含存档 → 强保护）
    deep = _deep_markers(path) if is_dir else set()
    if deep & {"save", "saves", "savesdir", "profile", "game-slot"}:
        return build(
            "protected", "游戏存档数据",
            "目录下层出现 save / profile / game-slot 等结构，是游戏存档的典型布局，"
            "通常还伴随着色器缓存目录。",
            "游戏把存档和渲染缓存放在用户目录，避免更新或重装时丢失。卸载游戏时不会一并移除。"
            "删除会丢失游戏进度，建议保留或先备份。",
            "high", sorted(deep))

    if deep & {"shadercache", "shader-cache", "shader_cache"}:
        return build(
            "protected", "游戏着色器缓存",
            "目录下层是 GPU 着色器（Shader）的编译产物缓存，首次运行时预编译并落盘，"
            "之后启动直接复用，避免每次重新编译。",
            "这类缓存位于固定路径，游戏卸载后不会被回收。可以删除，但下次启动需要重新编译，"
            "可能多等数分钟。若仍在玩游戏，建议保留。",
            "high", sorted(deep))

    # 2) 名称直接命中
    if "shader" in low:
        return build(
            "caution", "着色器缓存",
            "GPU 着色器的编译产物缓存。",
            "游戏或启动器卸载后不会被回收。删掉后下次启动需重新编译，可能多等数分钟。")

    if "save" in low or "profile" in low:
        return build(
            "protected", "存档 / 用户档案",
            "名称含 save / profile，通常是游戏存档或用户档案目录。",
            "游戏把存档放在用户目录而非应用包内，卸载时不会一并移除。删除会丢失进度。")

    # 3) 已知 SDK
    sdk = sdk_for(name)
    if sdk:
        _, display, what, why = sdk
        return build("safe", display, what, why)

    # 4) Electron / Chromium
    electron_markers = {"local storage", "session storage", "gpucache", "blob_storage", "shared_proto_db"}
    hits = electron_markers & lower_children
    if len(hits) >= 2 or ("preferences" in lower_children and "gpucache" in lower_children):
        has_user_data = bool({"cookies", "local storage", "trust tokens"} & lower_children)
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        hint = local_evidence.name_hint(name)
        # 只有 infer_owner 没认出比目录名更有力的身份时，才用静态名称字典补充描述；
        # 否则以本机证据（已装应用 / 目录自述 / 日志路径）为准，避免字典把真实软件名盖掉。
        hint_what = ""
        if hint and owner.lower() == name.lower():
            owner, hint_what = hint
        elif hint:
            hint_what = hint[1]
        display = owner
        extra = (hint_what + " ") if hint_what else ""
        what = ("这是「%s」的数据目录（%s）。%s目录内容（%s）显示它是基于 Chromium / Electron "
                "内核的桌面应用数据%s。"
                % (display, "；".join(basis), extra,
                   "、".join(sorted(hits)),
                   "，里面包含 Cookies 与本地存储，可能有登录状态" if has_user_data else ""))
        kind = "%s · 桌面应用数据" % display
        why = ("这是「%s」自己的用户数据目录；应用卸载时系统只删 .app 本体，"
               "不会清理这份目录，所以会作为残留出现。%s"
               % (display, "删除会一并清掉登录状态和本地设置。"
                  if has_user_data else "删除不影响系统或其他软件。"))
        conf = "high" if (hint or basis and basis[0].startswith("系统里已安装")) else "medium"
        if related and not hint:
            conf = "low"
            why += "\n\n注意：系统中存在名称相近的应用（%s），该目录可能属于它。" % related
        return build("caution" if has_user_data else "safe", kind, what, why, conf,
                     basis + sorted(hits))

    # 5) 空目录
    if is_empty:
        return build(
            "safe", "空目录",
            "一个空的数据目录，里面没有任何文件。",
            "应用卸载后目录被清空但外壳保留，或应用创建目录后从未写入内容。删除不影响任何数据。")

    # 6) 开机启动项
    if location.key == "launchAgents":
        return build(
            "safe", "残留开机启动项",
            "一个 LaunchAgent 配置文件，告诉系统在登录时自动运行某个程序。",
            "应用卸载时通常不会移除自己注册的启动项，于是系统每次登录仍会尝试加载一个"
            "已经不存在的程序。这类文件可以安全删除。")

    # 6b) 网络存储（HTTPStorages）
    if location.key == "httpStorages":
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "safe", "「%s」的网络存储" % owner,
            "这是「%s」网络层（NSURLSession）的 HTTP 缓存与 Cookie 数据库（%s）。"
            % (owner, "；".join(basis)),
            "属于网络临时数据，应用卸载后不会被清理；删除后应用会按需重新建立，"
            "不会影响账号或文档。", "medium", basis)

    # 6c) WebKit 网页数据：能认出归属应用/游戏时直接点名
    if location.key == "webkit":
        hint = local_evidence.name_hint(name)
        if hint:
            display, what = hint
            return build(
                "caution", display + " · 内嵌网页数据",
                what + " 这里存的是它通过系统 WebKit 保存的网页登录状态、本地存储与缓存。",
                "应用卸载后这些数据仍留在用户目录；删除后需要重新登录该应用的网页部分，"
                "但不会影响本地文档或游戏存档。")
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "caution", "「%s」的内嵌网页数据" % owner,
            "这是「%s」通过系统 WebKit 保存的内嵌网页数据（%s），里面可能有网页登录状态、"
            "本地存储和缓存。" % (owner, "；".join(basis)),
            "应用卸载后这些数据仍留在用户目录；删除后需要重新登录该应用的网页部分。",
            "medium", basis)

    # 6d) Cookie 文件
    if location.key == "cookies":
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "safe", "「%s」的 Cookie 文件" % owner,
            "这是「%s」保存的网页 Cookie（.binarycookies，%s）。" % (owner, "；".join(basis)),
            "应用卸载后 Cookie 文件不会自动删除；删掉只会让对应网页登录态失效，"
            "不影响本地文档。", "medium", basis)

    # 7) 偏好设置
    if location.key == "preferences":
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "safe", "「%s」的偏好设置" % owner,
            "这是「%s」的偏好设置文件（plist，%s），记录窗口位置、快捷键、开关状态等配置。"
            % (owner, "；".join(basis)),
            "macOS 的偏好设置由系统守护进程 cfprefsd 管理，卸载应用时系统不会通知它清理对应文件。"
            "这是系统层面的设计问题，几乎所有应用都会留下。", "medium", basis)

    # 8) 缓存（可再生）
    if location.key == "caches":
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "safe", "「%s」的缓存数据" % owner,
            "这是「%s」运行时生成的缓存文件（%s），用于加速加载；删掉后它会自动重新生成。"
            % (owner, "；".join(basis)),
            "缓存目录在应用卸载后不会被清理，是磁盘占用最常见的来源之一。"
            "删除不影响任何设置或数据，只是首次加载会稍慢。", "medium", basis)

    # 9) 日志
    if location.key == "logs":
        owner, basis = local_evidence.infer_owner(name, path, children, installed)
        return build(
            "safe", "「%s」的日志" % owner,
            "这是「%s」运行时产生的日志文件（%s），用于记录运行过程和排查问题。"
            % (owner, "；".join(basis)),
            "日志写入用户目录便于用户提交问题反馈，卸载应用不会清理这些文件。", "medium", basis)

    # 10) 本地证据层：只读目录里现成的元数据，把「无法确认」变成有依据的说明。
    #     不联网、不猜用途、不碰 risk —— 证据不足时原样走下面的兜底。
    try:
        clue = local_evidence.explain(name, path, children,
                                      installed=installed, location_key=location.key)
    except Exception:  # noqa: BLE001  证据层绝不能让扫描失败
        clue = None
    if clue:
        kind, what, why, ev = clue
        return build("caution", kind, what, why, "high", ev)

    # 11) 兜底：根据目录内/目录名证据指出它属于哪个软件或组件
    note = ""
    if related:
        note = "\n\n系统中存在名称相近的应用（%s），删除前请确认它是否还在使用这个目录。" % related
    owner, basis = local_evidence.infer_owner(name, path, children, installed)
    if owner:
        return build(
            "caution", "「%s」的数据" % owner,
            "这是「%s」保存在 %s 里的数据，内含 %d 个条目。归属依据：%s。%s"
            % (owner, location.title, len(children), "；".join(basis),
               "系统里找不到仍在使用的同名应用，通常是卸载后留下的。" if not related else ""),
            "应用卸载后这些数据不会自动消失；删除前可在 Finder 里确认里面是否还有文档、"
            "登录状态或项目配置。" + note,
            "medium" if related or not name.startswith(".") else "low",
            basis + children[:8])
    return build(
        "caution", "无法确认归属",
        "在系统中找不到对应应用的数据目录，内含 %d 个条目。无法自动判断具体用途。" % len(children),
        "可能是已卸载应用留下的数据，也可能是便携应用、命令行工具或手动安装的组件在用。"
        "建议先在 Finder 里看一下内容再决定。" + note,
        "low")


def _file_size(path: str) -> int:
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


# ---------------------------------------------------------------- 游戏目录拆分

SHADER_CACHE_NAMES = {"shadercache", "shader-cache", "shader_cache"}
GAME_DISPLAY_NAMES = {
    "HOGWARTS": "《霍格沃茨之遗》",
    "BOTW": "《塞尔达传说：旷野之息》",
    "TOTK": "《塞尔达传说：王国之泪》",
    "DMC4": "《鬼泣4》",
}


def shader_cache_items(parent: dict, root: str, location: Location) -> list:
    """游戏存档目录下单独拆出着色器缓存子目录。

    父目录里只要有 save / profile / game-slot 就整块标「游戏存档数据」保护，
    但同级的 ShaderCache / shader-cache 是可清的（删了只会重新编译）。
    这里把它们单独列成「谨慎」项，存档仍然锁在父项里。
    缓存搬到外置盘后，本机只留下一个指向外置盘的快捷方式（系统里叫符号链接）：
    不跟随删除，只说明它属于哪个游戏、指向哪里，删除只会移除这个快捷方式本身。
    """
    out = []

    def consider(cpath: str):
        name = os.path.basename(cpath)
        rel = os.path.relpath(cpath, root)
        is_link = os.path.islink(cpath)
        target = cpath
        # 尽量说清是哪个游戏的缓存：HOGWARTS/ShaderCache -> 《霍格沃茨之遗》；
        # 目录上一层不是已知游戏名时退回原名，并标明来自哪个启动器。
        game_key = os.path.basename(root.rstrip("/"))
        if not game_key or game_key.lower() in SHADER_CACHE_NAMES:
            rel_parts = [x for x in rel.split(os.sep) if x and x.lower() not in SHADER_CACHE_NAMES]
            game_key = rel_parts[-1] if rel_parts else ""
        game = GAME_DISPLAY_NAMES.get(game_key.upper(), ("「%s」" % game_key) if game_key else "这个游戏")
        is_launcher = "MacNativeGames" in root
        owner_prefix = ("这是 MacNativeGames 启动器里的" + game) if is_launcher else ("这是" + game)
        display_name = "%s画面缓存" % game
        if is_link:
            # 只读链接文字，不跟随到目标盘：避免首次扫描时触发 macOS
            # 「访问可移除宗卷」权限弹窗，也不统计外接盘上的体积。
            try:
                target = os.readlink(cpath)
            except OSError:
                return
            if not os.path.isabs(target):
                target = os.path.normpath(os.path.join(os.path.dirname(cpath), target))
            size = 0
            ev = []
            what = ("%s用来加快画面加载的缓存快捷方式（系统里叫「符号链接」）："
                    "实际缓存指向外接硬盘上的 %s 文件夹；%s 上的这个位置只是一个指向它的快捷方式，"
                    "不是缓存本体（本工具不访问外接盘，所以这里不显示它的体积）。"
                    % (owner_prefix, target, os.path.basename(cpath)))
            why = ("删掉这里只会去掉那个快捷方式，不会删除外接硬盘里的缓存文件。"
                   "接回外接硬盘并运行游戏时，游戏可以复用或重新生成缓存；不确定的话建议保留。")
            kind = "游戏画面缓存快捷方式（指向外接硬盘）"
            out.append({
                "id": cpath, "name": display_name, "path": cpath,
                "location": location.key, "locationTitle": location.title,
                "locationShort": location.short, "sizeBytes": 0,
                "mtime": mtime_of(cpath), "risk": "caution", "kind": kind,
                "whatItIs": what, "whyLeft": why, "confidence": "high",
                "relatedApp": parent.get("relatedApp"), "evidence": ["→ " + target],
                "parent": parent.get("path", ""),
            })
            return
        if not os.path.isdir(target):
            return
        try:
            size = directory_size(target, cap=60000)
        except OSError:
            size = 0
        try:
            ev = sorted(n for n in os.listdir(target) if not n.startswith("."))[:8]
        except OSError:
            ev = []
        if False:
            what = ("%s用来加快画面加载的缓存（游戏内目录名 ShaderCache，"
                    "也叫做「着色器缓存」：把画面渲染需要反复计算的结果先存起来，"
                    "下次启动游戏直接复用）。" % owner_prefix)
            why = ("删掉不影响存档，但下次启动需要重新计算这些画面数据，可能多等数分钟；"
                   "仍在这个游戏里玩的话建议保留。")
            kind = "游戏画面缓存"
        out.append({
            "id": cpath, "name": display_name, "path": cpath,
            "location": location.key, "locationTitle": location.title,
            "locationShort": location.short, "sizeBytes": size,
            "mtime": mtime_of(target), "risk": "caution", "kind": kind,
            "whatItIs": what, "whyLeft": why, "confidence": "high",
            "relatedApp": parent.get("relatedApp"), "evidence": ev,
            "parent": parent.get("path", ""),
        })

    try:
        children = sorted(os.listdir(root))
    except OSError:
        return out
    for child in children:
        if child.startswith("."):
            continue
        cpath = os.path.join(root, child)
        if child.lower() in SHADER_CACHE_NAMES:
            if os.path.islink(cpath) or os.path.isdir(cpath):
                consider(cpath)
            continue
        if os.path.islink(cpath) or not os.path.isdir(cpath):
            continue
        try:
            subs = sorted(os.listdir(cpath))
        except OSError:
            continue
        for sub in subs:
            if sub.lower() in SHADER_CACHE_NAMES:
                sp = os.path.join(cpath, sub)
                if os.path.islink(sp) or os.path.isdir(sp):
                    consider(sp)
    return out


def _human_bytes(n) -> str:
    v = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return ("%d %s" % (v, unit)) if unit == "B" else ("%.1f %s" % (v, unit))
        v /= 1024.0
    return "%.1f TB" % v


# ---------------------------------------------------------------- 扫描调度


class ScanState:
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
            "mode": "orphan",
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


def run_scan(state: ScanState):
    state.running = True
    state.items = []
    state.progress = 0.0
    state.error = None
    state.status = "正在读取已安装应用…"

    try:
        installed = InstalledApps()
        state.installed_count = len(installed.bundle_ids)
        state.status = "已找到 %d 个应用，开始扫描残留…" % len(installed.bundle_ids)

        found = []
        total = len(LOCATIONS)
        for index, location in enumerate(LOCATIONS):
            state.status = "正在扫描 %s…" % location.title
            state.progress = index / total

            for name, path, is_dir in candidates(location, installed):
                item = analyze(name, path, location, is_dir, installed)
                if item:
                    found.append(item)
                    # 游戏存档目录整块受保护，但同级的着色器缓存可以单独拆出来提示
                    if is_dir and item.get("kind") == "游戏存档数据":
                        found.extend(shader_cache_items(item, path, location))
            found.sort(key=lambda x: -x["sizeBytes"])
            state.items = list(found)

        found.sort(key=lambda x: -x["sizeBytes"])
        state.items = found
        state.progress = 1.0
        state.status = "扫描完成：发现 %d 项残留" % len(found)
        state.finished_at = time.time()
    except Exception as exc:  # noqa: BLE001
        state.error = str(exc)
        state.status = "扫描出错：%s" % exc
    finally:
        state.running = False


if __name__ == "__main__":
    st = ScanState()
    run_scan(st)
    for it in st.items:
        print("%-10s %-14s %8.1fMB  %-40s %s" % (
            it["risk"], it["kind"][:12], it["sizeBytes"] / 1048576, it["name"], it["confidence"]))
    print("\n共 %d 项" % len(st.items))
