"""本地证据增强：目录内容线索 + 已安装应用匹配。

只读目录项名称、少量非敏感配置文件片段，不读取文档正文、历史、cookie、token。
"""

from __future__ import annotations

import json
import os
import plistlib
import re

HOME = os.path.expanduser("~")
APP_ROOTS = [
    "/Applications", os.path.join(HOME, "Applications"), "/System/Applications",
    "/System/Applications/Utilities", "/Applications/Utilities",
]
SENSITIVE_PARTS = (
    "auth", "token", "secret", "credential", "cookie", "session", "history",
    "jwt", "key", "password", "passwd", ".sqlite", "-wal", "-shm", "logs?",
)
CONFIG_NAMES = (
    "config.toml", "config.json", "config.yaml", "config.yml",
    "settings.json", "package.json", "manifest.json", "installed-plugins.json",
)
MAX_DIR_ENTRIES = 14
MAX_CONFIG_FILES = 3
MAX_SNIPPET = 240
GENERIC_TOKENS = {
    "cache", "data", "temp", "tmp", "logs", "log", "config", "service", "services",
    "tools", "tool", "app", "apps", "monitor", "backup", "backups", "home", "user",
    "users", "files", "file", "download", "downloads", "library", "support", "local",
    "state", "store", "storage", "session", "sessions", "history", "plugin", "plugins",
    "apple", "google", "microsoft", "adobe", "amazon", "meta", "system", "mac", "macos",
    "com", "org", "net", "inc", "ltd", "client", "helper", "agent", "daemon",
}

# 反向域名（bundle id）目录的厂商前缀 → 普通用户看得懂的公司/产品名
VENDOR_LABELS = {
    "apple": "macOS 系统组件（Apple）",
    "google": "Google",
    "microsoft": "Microsoft",
    "tencent": "腾讯",
    "netease": "网易",
    "alibaba": "阿里巴巴",
    "aliyun": "阿里云",
    "taobao": "阿里系（淘宝 / 支付宝）",
    "xiaomi": "小米",
    "baidu": "百度",
    "bytedance": "字节跳动",
    "dance": "字节跳动",
    "huawei": "华为",
    "bilibili": "哔哩哔哩",
    "zhihu": "知乎",
    "sina": "新浪",
    "weibo": "微博",
    "mozilla": "Mozilla（Firefox）",
    "adobe": "Adobe",
    "jetbrains": "JetBrains",
    "docker": "Docker",
    "spotify": "Spotify",
    "valve": "Valve / Steam",
    "steampowered": "Steam",
    "ea": "EA",
    "ubisoft": "Ubisoft（育碧）",
    "blizzard": "暴雪",
    "riotgames": "Riot Games",
    "miHoYo": "米哈游",
    "mihoyo": "米哈游",
    "hoyoverse": "HoYoverse",
    "neteasegames": "网易游戏",
}
_REVERSE_DNS_RE = re.compile(r"^(com|org|net|cn|io|cc|tv|me|app|dev)\.([A-Za-z0-9][A-Za-z0-9-]*)\.(.+)$")
_KEEP_TAIL_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff]{1,60}$")

# 跨用户通用的知名软件数据目录约定（只作兜底，知识包/本机证据优先）
KNOWN_DIR_CONVENTIONS = {
    ".codex": ("OpenAI Codex", "OpenAI Codex（Codex CLI / IDE 扩展）的本地配置、会话与插件数据目录。"),
    ".trae": ("Trae", "Trae AI IDE 的本地数据目录（插件、会话、工具宿主等）。"),
    ".trae-cn": ("Trae CN", "Trae 国内版 AI IDE 的本地数据目录（插件、内置技能、会话、工具宿主等）。"),
    ".cursor": ("Cursor", "Cursor AI 编辑器的本地数据目录（配置、扩展与缓存）。"),
    ".vscode": ("Visual Studio Code", "Visual Studio Code 的本地扩展与配置数据目录。"),
    ".wine": ("Wine", "Wine（在 macOS/Linux 上运行 Windows 程序的兼容层）的本地前缀与配置目录。"),
    ".gradle": ("Gradle", "Gradle 构建工具的本地缓存目录（依赖与构建缓存，可重新生成）。"),
    ".npm": ("npm", "npm 的本地缓存与配置目录。"),
    ".yarn": ("Yarn", "Yarn 包管理器的本地缓存目录。"),
    ".pnpm-store": ("pnpm", "pnpm 包管理器的本地内容寻址存储目录。"),
    ".cargo": ("Cargo（Rust）", "Rust 的 Cargo 包管理器与构建工具的本地缓存目录。"),
    ".rustup": ("rustup（Rust）", "Rust 工具链管理器 rustup 的本地安装与配置目录。"),
    ".docker": ("Docker", "Docker Desktop / Docker CLI 的本地配置与镜像构建缓存目录。"),
    ".ollama": ("Ollama", "Ollama 本地大模型运行时的模型与配置目录。"),
    ".minimax": ("MiniMax（MiniMax Agent / Mavis）", "MiniMax 桌面 Agent（名为 Mavis 的运行时）的本地配置、技能、会话与插件数据目录。"),
    ".wxapplet": ("微信小程序运行时（WeChat / XWeb）", "微信内置小程序运行时（XWeb / MMKV 存储）的本地缓存与配置目录。"),
}
_OWNER_KEYS_RE = re.compile(
    r"(?<![A-Za-z])(?:name|service|application|product|displayName|appName|applicationName|title)"
    r"\s*[:=]\s*(?:\"([^\"]{2,40})\"|'([^']{2,40})'|([A-Za-z][A-Za-z0-9._+-]{1,30}))",
    re.I,
)
_APP_PATH_RE = re.compile(r"([A-Za-z][A-Za-z0-9 .+-]{1,32})\.app\b")

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|authorization|cookie|access[_-]?key)"
    r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)

_APP_CACHE = None


def _redact(text):
    s = str(text or "")
    if HOME and HOME != "/":
        s = s.replace(HOME, "~")
    return s


def _is_sensitive(name):
    low = (name or "").lower()
    return any(part in low for part in SENSITIVE_PARTS)


def _scrub_secrets(text):
    s = str(text or "")
    s = _SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "[已隐藏]", s)
    s = re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-[已隐藏]", s)
    return s


def _tokens(name):
    base = str(name or "").strip().lstrip(".").lower()
    parts = [p for p in re.split(r"[^a-z0-9]+", base) if len(p) >= 3]
    joined = re.sub(r"[^a-z0-9]+", "", base)
    out = list(parts)
    if len(joined) >= 4 and joined not in out:
        out.append(joined)
    return out


def _app_name_and_bundle(path):
    name = os.path.splitext(os.path.basename(path))[0]
    bundle_id = ""
    plist_path = os.path.join(path, "Contents", "Info.plist")
    try:
        with open(plist_path, "rb") as fh:
            info = plistlib.load(fh)
        if isinstance(info, dict):
            name = str(info.get("CFBundleDisplayName") or info.get("CFBundleName") or name)
            bundle_id = str(info.get("CFBundleIdentifier") or "")
    except Exception:  # noqa: BLE001
        pass
    return name, bundle_id


def installed_apps(force=False):
    """扫描常用应用目录，返回 [{name, bundleId, path}]（进程内缓存）。"""
    global _APP_CACHE
    if _APP_CACHE is not None and not force:
        return _APP_CACHE
    apps = []
    seen = set()
    for root in APP_ROOTS:
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for entry in names:
            if not entry.endswith(".app"):
                continue
            path = os.path.join(root, entry)
            if path in seen or not os.path.isdir(path):
                continue
            seen.add(path)
            name, bundle_id = _app_name_and_bundle(path)
            apps.append({
                "name": name,
                "bundleId": bundle_id,
                "bundleKey": re.sub(r"[^a-z0-9]+", "", bundle_id.lower()),
                "nameKey": re.sub(r"[^a-z0-9]+", "", name.lower()),
                "path": path,
            })
    _APP_CACHE = apps
    return apps


def match_installed_apps(item_name, apps):
    tokens = [t for t in _tokens(item_name) if t not in GENERIC_TOKENS]
    if not tokens:
        return []
    matched = []
    seen = set()
    for app in apps or []:
        hay = (app.get("nameKey") or "") + " " + (app.get("bundleKey") or "")
        hit = None
        for tok in sorted(tokens, key=len, reverse=True):
            if len(tok) >= 3 and tok in hay:
                hit = tok
                break
        if hit and app["name"] not in seen:
            seen.add(app["name"])
            matched.append((app, hit))
    # 更具体的长 token 优先，最多给 2 个，避免通用词带出无关应用
    matched.sort(key=lambda pair: (-len(pair[1]), pair[0].get("name") or ""))
    return matched[:2]


def _dir_listing(path):
    entries = []
    try:
        with os.scandir(path) as it:
            items = sorted(list(it), key=lambda e: e.name.lower())
    except OSError:
        return []
    dirs = []
    files = []
    for e in items:
        if _is_sensitive(e.name):
            continue
        try:
            is_dir = e.is_dir(follow_symlinks=False)
        except OSError:
            is_dir = False
        label = e.name + ("/" if is_dir else "")
        (dirs if is_dir else files).append(label)
    # 目录和文件都保留：文件往往直接暴露软件名（如 config.toml）
    file_slots = min(len(files), 5)
    dir_slots = max(0, MAX_DIR_ENTRIES - file_slots)
    entries = dirs[:dir_slots] + files[:file_slots]
    return entries[:MAX_DIR_ENTRIES]


def _json_summary(text):
    try:
        obj = json.loads(text)
    except ValueError:
        return ""
    if not isinstance(obj, dict):
        return ""
    keys = [str(k) for k in list(obj.keys())[:10]]
    interesting = []
    SAFE_VALUE_KEYS = (
        "name", "appname", "displayname", "productname", "ownername", "vendorname",
        "title", "bundleid", "application", "applicationname", "service",
    )
    for k, v in obj.items():
        low = str(k).lower()
        if not (low in SAFE_VALUE_KEYS or low.endswith(("name", "title", "bundleid"))):
            continue
        if any(bad in low for bad in ("phone", "openid", "email", "user", "token", "key", "secret")):
            continue
        if isinstance(v, (str, int, float, bool)) and len(str(v)) <= 80:
            interesting.append("%s=%s" % (k, v))
        elif isinstance(v, list) and v and all(isinstance(x, str) for x in v[:3]):
            interesting.append("%s=%s" % (k, ",".join(v[:3])))
    bits = []
    if keys:
        bits.append("字段：" + ", ".join(keys[:8]))
    if interesting:
        bits.append("；".join(interesting[:4]))
    return "；".join(bits)


def _config_snippets(path):
    hints = []
    try:
        names = sorted(os.listdir(path), key=lambda n: (0 if n.lower().startswith("config") else 1, n.lower()))
    except OSError:
        return hints
    for name in names:
        low = name.lower()
        if _is_sensitive(low):
            continue
        if not (low in CONFIG_NAMES or low.endswith((".toml", ".yml", ".yaml", ".ini", ".cfg", ".conf"))):
            continue
        fpath = os.path.join(path, name)
        if not os.path.isfile(fpath) or os.path.islink(fpath):
            continue
        try:
            if os.path.getsize(fpath) > 16384:
                continue
            with open(fpath, "rb") as fh:
                raw = fh.read(4096)
        except OSError:
            continue
        text = raw.decode("utf-8", "ignore")
        if low.endswith(".json"):
            summary = _json_summary(text)
            if summary:
                hints.append("配置文件 %s：%s" % (name, _scrub_secrets(_redact(summary))[:MAX_SNIPPET]))
        else:
            compact = re.sub(r"\s+", " ", text).strip()
            if compact:
                hints.append("配置文件 %s：%s" % (name, _scrub_secrets(_redact(compact))[:MAX_SNIPPET]))
        if len(hints) >= MAX_CONFIG_FILES:
            break
    return hints


def probe_item(item, apps=None):
    """返回本地证据线索字符串列表。"""
    path = str(item.get("path") or "")
    name = item.get("name") or os.path.basename(path)
    hints = []
    if apps is None:
        apps = installed_apps()
    matched = match_installed_apps(name, apps)
    for app, token in matched:
        hint = "本机已安装应用匹配：%s" % app["name"]
        if app.get("bundleId"):
            hint += "（bundle id：%s）" % app["bundleId"]
        hint += "，匹配线索：%s" % token
        hints.append(hint)
    if path and os.path.isdir(path) and not os.path.islink(path):
        listing = _dir_listing(path)
        if listing:
            hints.append("目录内容（前 %d 项）：%s" % (len(listing), "、".join(listing)))
        hints.extend(_config_snippets(path))
    return hints


def _listing_line(hints):
    for hint in hints or []:
        if hint.startswith("目录内容"):
            return hint.split("：", 1)[-1]
    return ""


def reverse_dns_attribution(item_name, listing=""):
    """识别 com.apple.xxx / com.tencent.xxx / com.xxx.Game 这类 bundle id 目录名。

    不依赖本机安装应用与知识包，至少说清楚是哪个厂商/包标识以及它属于什么类型的数据。
    """
    base = str(item_name or "").strip()
    if base.lower().startswith("caches/"):
        base = base.split("/", 1)[1]
    base = base.rstrip("/")
    m = _REVERSE_DNS_RE.match(base)
    if not m:
        return {}
    tld, vendor, tail = m.group(1).lower(), m.group(2).lower(), m.group(3).strip(".")
    if not tail or not _KEEP_TAIL_RE.match(tail):
        return {}
    tail_display = tail
    if re.fullmatch(r"[A-Za-z0-9_-]+", tail_display) and tail_display.islower():
        # 保留原始大小写不丢失；小写包名原样展示，不强行改单词
        tail_display = tail
    vendor_label = VENDOR_LABELS.get(vendor) or VENDOR_LABELS.get(vendor.lower())
    listing_part = ("目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])) if listing else ""
    if vendor == "apple" or vendor_label == "macOS 系统组件（Apple）":
        owner = "macOS 系统组件（%s）" % tail_display
        purpose = ("这是 Apple/macOS 系统组件「%s」（bundle id：%s）在本机生成的数据或缓存目录；"
                   "属于系统组件，不是用户安装的第三方软件。%s" % (tail_display, base, listing_part))
        basis = "目录名采用反向域名格式（bundle id）：%s，厂商前缀 %s 属于 Apple 系统组件。" % (base, tld + "." + vendor)
        conf = "medium"
    elif vendor_label:
        has_readable_tail = bool(re.search(r"[\u4e00-\u9fff]", tail_display)) or len(tail_display) >= 4
        owner = ("%s（%s）" % (vendor_label, tail_display)) if tail_display else vendor_label
        purpose = ("这是「%s」旗下的「%s」（bundle id：%s）在本机生成或使用的数据/缓存目录。%s"
                   % (vendor_label, tail_display, base, listing_part))
        basis = ("目录名采用反向域名格式（bundle id）：%s；厂商前缀 %s 对应 %s，末段「%s」是具体应用或组件。"
                 % (base, tld + "." + vendor, vendor_label, tail_display))
        conf = "medium" if has_readable_tail else "low"
    else:
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", tail_display))
        owner = "「%s」相关应用/游戏" % tail_display
        purpose = ("这是 bundle id 为 %s 的应用或游戏「%s」在本机的数据/缓存目录；目录名遵循反向域名格式，"
                   "前缀 %s.%s 是开发者标识，末段「%s」是应用或组件名。%s"
                   % (base, tail_display, tld, vendor, tail_display, listing_part))
        basis = ("目录名本身是应用包标识（bundle id）：%s；末段「%s」是应用/游戏名，"
                 "前缀 %s.%s 是开发者标识。" % (base, tail_display, tld, vendor))
        conf = "medium" if has_cjk or len(tail_display) >= 4 else "low"
    return {
        "owner": owner, "confidence": conf, "basis": basis, "purpose": purpose,
        "source": "reverseDns", "bundleId": base,
    }


def _build_attribution(item, apps, hints):
    """结合本机应用匹配、配置字段、目录名约定给出确定的归属候选。"""
    name = str(item.get("name") or "")
    listing = _listing_line(hints)
    matched = match_installed_apps(name, apps)
    if matched:
        app, token = matched[0]
        basis = "本机已安装应用匹配：%s（bundle id：%s），匹配线索：%s" % (
            app["name"], app.get("bundleId") or "未知", token)
        confident = len(token) >= 4 or (app.get("bundleKey") and token in app["bundleKey"])
        purpose = "这是「%s」在本机生成或使用的数据/配置目录。" % app["name"]
        if listing:
            purpose += "目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])
        else:
            purpose += "目录内容属于该软件运行时或用户数据，不是系统目录。"
        return {
            "owner": app["name"], "confidence": "high" if confident else "medium",
            "basis": basis, "purpose": purpose,
            "source": "installedApp", "bundleId": app.get("bundleId") or "",
        }
    # 配置文件中显式写出的软件名（例如 name: MiniMax / service = "Codex CLI"）
    for hint in hints or []:
        if not hint.startswith("配置文件 "):
            continue
        body = hint.split("：", 1)[-1]
        for m in _OWNER_KEYS_RE.finditer(body):
            val = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            low = val.lower()
            if not val or low in {"custom", "default", "true", "false", "null", "none", "main", "config", "local", "prod", "dev"}:
                continue
            fname = hint.split("：", 1)[0].replace("配置文件 ", "", 1).strip()
            listing_part = ("目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])) if listing else ""
            return {
                "owner": val, "confidence": "medium",
                "basis": "配置文件 %s 中的字段：%s" % (fname, m.group(0).strip()),
                "purpose": "这是「%s」使用的本地数据/配置目录。%s" % (val, listing_part),
                "source": "config", "bundleId": "",
            }
    key = name.lower()
    conv = KNOWN_DIR_CONVENTIONS.get(key)
    if not conv:
        # 允许 .trae-cn-xxx 这类带后缀的目录按前缀命中已知约定
        for ck, cv in KNOWN_DIR_CONVENTIONS.items():
            if key.startswith(ck + "-") or key.startswith(ck + "_"):
                conv = cv
                break
    if conv:
        owner, purpose = conv
        listing_part = ("目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])) if listing else ""
        return {
            "owner": owner, "confidence": "medium",
            "basis": "目录名「%s」符合常见软件数据目录约定，且目录内容相符" % name,
            "purpose": purpose + listing_part,
            "source": "convention", "bundleId": "",
        }
    dns_attr = reverse_dns_attribution(name, listing)
    if dns_attr:
        return dns_attr
    # 配置里出现 xxx.app 路径时作为弱候选
    for hint in hints or []:
        if hint.startswith("配置文件 "):
            m = _APP_PATH_RE.search(hint)
            if m and len(m.group(1)) <= 28:
                owner = m.group(1).strip()
                return {
                    "owner": owner, "confidence": "medium",
                    "basis": "配置文件路径中出现应用名：%s.app" % owner,
                    "purpose": "这是「%s」相关的本地数据/配置目录。" % owner,
                    "source": "configPath", "bundleId": "",
                }
    return {}


def enrich_item(item, apps=None):
    """把线索写入 item['localHints'] 并合并进 evidence（幂等）。"""
    try:
        hints = probe_item(item, apps=apps)
    except Exception:  # noqa: BLE001
        hints = []
    old_hints = item.get("localHints")
    if isinstance(old_hints, list):
        merged_hints = list(old_hints)
        for h in hints:
            if h not in merged_hints:
                merged_hints.append(h)
        hints = merged_hints
    item["localHints"] = hints
    try:
        attr = _build_attribution(item, apps or [], hints)
    except Exception:  # noqa: BLE001
        attr = {}
    if attr:
        item["attributionHint"] = attr
    evidence = item.get("evidence")
    if not isinstance(evidence, list):
        evidence = [str(evidence)] if evidence else []
    for h in reversed(hints):
        if h not in evidence:
            evidence.insert(0, h)
    item["evidence"] = evidence[:20]
    return item