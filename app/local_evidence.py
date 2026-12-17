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
METADATA_NAMES = (
    "package.json", "pyproject.toml", "Cargo.toml", "go.mod", "composer.json",
)
MAX_DIR_ENTRIES = 14
MAX_CONFIG_FILES = 3
MAX_METADATA_FILES = 3
MAX_METADATA_DIRS = 12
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
_REVERSE_DNS_RE = re.compile(r"^(com|org|net|cn|io|cc|tv|me|app|dev|ai|co|xyz|uk|jp|de|fr|tw|hk)\.([A-Za-z0-9][A-Za-z0-9-]*)\.(.+)$")
_KEEP_TAIL_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff]{1,60}$")

# 跨用户通用的知名软件数据目录约定（只作兜底，知识包/本机证据优先）
KNOWN_DIR_CONVENTIONS = {
    "diagnosticreports": ("macOS 诊断报告（DiagnosticReports）", "macOS 系统保存的应用崩溃日志与诊断报告的目录，常出现在 ~/Library/Logs 下，用于排查应用异常退出。"),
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
    ".claude": ("Claude Code（Anthropic）", "Anthropic 的 Claude Code 命令行/桌面工具的本地配置、会话与项目记忆目录。"),
    ".gemini": ("Gemini CLI（Google）", "Google Gemini CLI 的本地配置、会话与缓存目录。"),
    ".qwen": ("Qwen Code", "通义千问 Qwen Code 命令行工具的本地配置、会话与缓存目录。"),
    ".opencode": ("OpenCode", "OpenCode AI 编程工具的本地配置、会话与插件数据目录。"),
    ".aider": ("Aider", "Aider AI 结对编程工具的本地配置与缓存目录。"),
    ".windsurf": ("Windsurf", "Windsurf AI 编辑器的本地配置、扩展与缓存目录。"),
    ".kiro": ("Kiro", "Kiro AI IDE 的本地配置、会话与缓存目录。"),
    ".zed": ("Zed", "Zed 协作编辑器的本地配置、扩展与缓存目录。"),
    ".bun": ("Bun", "Bun JavaScript 运行时/包管理器的本地缓存与全局安装目录。"),
    ".deno": ("Deno", "Deno 运行时与包管理器的本地缓存与配置目录。"),
    ".volta": ("Volta", "Volta Node.js 版本管理器的本地工具链与配置目录。"),
    ".fnm": ("fnm", "fnm（Fast Node Manager）的 Node.js 版本与配置目录。"),
    ".asdf": ("asdf", "asdf 多语言版本管理器的插件、版本与配置目录。"),
    ".mise": ("mise", "mise（原 rtx）开发环境/版本管理器的本地配置与安装目录。"),
    ".nuget": ("NuGet（.NET）", "NuGet 包管理器的本地包缓存目录。"),
    ".dotnet": (".NET CLI / .NET 运行时", ".NET CLI 的本地工具、模板、遥测与 NuGet 相关配置目录。"),
    ".composer": ("Composer（PHP）", "PHP Composer 包管理器的本地缓存与配置目录。"),
    ".gem": ("RubyGems", "RubyGems 的本地 gem 安装与缓存目录。"),
    ".bundle": ("Bundler（Ruby）", "Bundler 的本地配置与 gem 安装目录。"),
    ".go": ("Go（GOPATH）", "Go 语言工具链的本地工作区（pkg/mod 模块缓存、bin 工具等）。"),
    ".swiftpm": ("Swift Package Manager", "Swift Package Manager 的本地包缓存与配置目录。"),
    ".konan": ("Kotlin/Native", "Kotlin/Native 编译器的本地工具链与依赖缓存目录。"),
    ".node-gyp": ("node-gyp", "node-gyp 下载的 Node.js 头文件与构建工具缓存目录。"),
    ".lmstudio": ("LM Studio", "LM Studio 本地大模型客户端的模型、配置与缓存目录。"),
    ".aws": ("AWS CLI（Amazon Web Services）", "AWS CLI 的本地配置、凭证与缓存目录（注意可能含访问密钥，不要随意删除）。"),
    ".azure": ("Azure CLI（Microsoft）", "Azure CLI 的本地配置、登录凭证与缓存目录。"),
    ".config": ("XDG 配置目录（多个命令行工具共用）", "macOS 上许多命令行工具共用的 XDG 配置目录，内部按软件名分子目录；需看子目录才知道具体属于谁。"),
    ".kube": ("Kubernetes / kubectl", "kubectl 与 Kubernetes 工具的本地集群配置与缓存目录。"),
    ".terraform.d": ("Terraform", "Terraform 的本地插件、凭证与缓存目录。"),
    ".android": ("Android SDK / Android Studio", "Android SDK 的本地工具链、模拟器与调试配置目录。"),
    ".pub-cache": ("Dart / Flutter pub", "Dart 与 Flutter 的 pub 包管理器本地包缓存目录。"),
    ".conda": ("Conda", "Conda 的本地环境、包缓存与配置目录。"),
    ".m2": ("Maven", "Apache Maven 的本地依赖仓库与配置目录。"),
    ".pyenv": ("pyenv", "pyenv 的 Python 版本与插件目录。"),
    ".rbenv": ("rbenv", "rbenv 的 Ruby 版本与插件目录。"),
    ".jupyter": ("Jupyter", "Jupyter Notebook/Lab 的本地配置、内核与运行时数据目录。"),
    ".expo": ("Expo", "Expo React Native 开发工具的本地配置与构建缓存目录。"),
    ".sdkman": ("SDKMAN!", "SDKMAN! 的 Java/多语言 SDK 版本管理目录。"),
    ".cocoapods": ("CocoaPods", "CocoaPods 的本地依赖缓存与配置目录。"),
    ".platformio": ("PlatformIO", "PlatformIO 嵌入式开发平台的工具链、框架与包缓存目录。"),
    ".espressif": ("Espressif ESP-IDF", "乐鑫 ESP-IDF 嵌入式开发框架的工具链与包缓存目录。"),
    ".npm": ("npm", "npm 的本地缓存与配置目录。"),
    ".yarn": ("Yarn", "Yarn 包管理器的本地缓存目录。"),
    ".pnpm-store": ("pnpm", "pnpm 包管理器的本地内容寻址存储目录。"),
    ".cache": ("多个命令行工具共用（XDG 缓存目录）", "许多命令行工具共用的 XDG 缓存目录，内部通常按软件名分目录。"),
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
        name_key = app.get("nameKey") or ""
        bundle_key = app.get("bundleKey") or ""
        best = None
        for tok in sorted(tokens, key=len, reverse=True):
            if len(tok) < 3:
                continue
            score = 0
            if tok in name_key:
                score = 120 + (60 if name_key == tok else 0) + len(tok) * 2
            elif tok in bundle_key:
                score = 70 + (30 if bundle_key == tok or bundle_key.endswith(tok) else 0) + len(tok) * 2
            if score and (best is None or score > best[0]):
                best = (score, tok)
        if best and app["name"] not in seen:
            seen.add(app["name"])
            matched.append((best[0], app, best[1]))
    # 应用显示名精确/包含匹配优先于只在 bundle id 里出现的匹配，避免 WebGent 抢走 WorkBuddy 目录
    matched.sort(key=lambda row: (-row[0], row[1].get("name") or ""))
    return [(app, tok) for _, app, tok in matched[:2]]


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


def _metadata_json_summary(label, text):
    try:
        obj = json.loads(text)
    except ValueError:
        return ""
    if not isinstance(obj, dict):
        return ""
    allowed = ("name", "productName", "description", "homepage", "repository", "appId", "author")
    bits = []
    for key in allowed:
        val = obj.get(key)
        if isinstance(val, dict):
            val = val.get("name") or val.get("url") or ""
        if not isinstance(val, (str, int, float)):
            continue
        val = str(val).strip()
        if not val or len(val) > 120:
            continue
        if key == "description":
            val = _scrub_secrets(_redact(val))[:120]
        bits.append("%s=%s" % (key, val))
        if len(bits) >= 3:
            break
    return "；".join(bits)


def _metadata_toml_summary(text):
    bits = []
    for key in ("name", "description"):
        m = re.search(r'(?m)^\s*%s\s*=\s*["\']([^"\']{2,120})["\']' % key, text)
        if m:
            val = m.group(1).strip()
            if key == "description":
                val = _scrub_secrets(_redact(val))[:120]
            bits.append("%s=%s" % (key, val))
    return "；".join(bits[:3])


def _metadata_gomod_summary(text):
    m = re.search(r"(?m)^\s*module\s+(\S+)", text)
    if m:
        return "module=%s" % m.group(1)[:120]
    return ""


def _plist_summary(fpath):
    try:
        if os.path.getsize(fpath) > 65536:
            return ""
        with open(fpath, "rb") as fh:
            info = plistlib.load(fh)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(info, dict):
        return ""
    bits = []
    app_name = ""
    for key, label in (("CFBundleDisplayName", "应用名"), ("CFBundleName", "应用名"),
                       ("CFBundleIdentifier", "bundle id"),
                       ("CFBundleShortVersionString", "版本")):
        val = info.get(key)
        if not isinstance(val, str) or not val.strip():
            continue
        if label == "应用名":
            if app_name:
                continue
            app_name = val.strip()[:100]
        bits.append("%s=%s" % (label, val.strip()[:100]))
    return "；".join(bits)


def _metadata_hints(path):
    """只读常见项目/应用元数据文件（package.json、pyproject.toml、Info.plist 等），
    让完全陌生目录也能自动说清是哪个项目或应用生成的。"""
    hints = []
    candidates = []
    try:
        root_entries = sorted(os.listdir(path))
    except OSError:
        return hints
    skip_dirs = {"node_modules", "caches", "cache", "logs", "log", "tmp", "temp",
                 "__pycache__", "site-packages", "venv", ".venv", "dist", "build"}
    queue = [(path, "", 0)]
    visited_dirs = 0
    while queue and visited_dirs < MAX_METADATA_DIRS:
        cur, rel, depth = queue.pop(0)
        visited_dirs += 1
        try:
            entries = sorted(os.listdir(cur))
        except OSError:
            continue
        for entry in entries:
            if _is_sensitive(entry):
                continue
            full = os.path.join(cur, entry)
            low = entry.lower()
            label = (rel + "/" + entry).lstrip("/")
            if entry in ("package.json", "pyproject.toml", "Cargo.toml", "go.mod", "composer.json"):
                candidates.append((label, full))
            elif low == "info.plist":
                candidates.append((label, full))
            elif low.endswith((".app", ".bundle")):
                plist_path = os.path.join(full, "Contents", "Info.plist")
                if os.path.isfile(plist_path) and not os.path.islink(plist_path):
                    candidates.append((label + "/Contents/Info.plist", plist_path))
                continue
            if (depth < 2 and low not in skip_dirs and not entry.startswith(".")
                    and os.path.isdir(full) and not os.path.islink(full)):
                queue.append((full, label, depth + 1))
    seen = set()
    for label, fpath in candidates:
        if len(hints) >= MAX_METADATA_FILES:
            break
        if fpath in seen or not os.path.isfile(fpath) or os.path.islink(fpath):
            continue
        seen.add(fpath)
        low = os.path.basename(fpath).lower()
        try:
            if os.path.getsize(fpath) > 65536:
                continue
            if low == "info.plist":
                summary = _plist_summary(fpath)
                if summary:
                    hints.append("应用元数据 %s：%s" % (label, _scrub_secrets(_redact(summary))[:MAX_SNIPPET]))
                continue
            with open(fpath, "rb") as fh:
                text = fh.read(16384).decode("utf-8", "ignore")
        except OSError:
            continue
        if low in ("package.json", "composer.json"):
            summary = _metadata_json_summary(label, text)
        elif low in ("pyproject.toml", "cargo.toml"):
            summary = _metadata_toml_summary(text)
        elif low == "go.mod":
            summary = _metadata_gomod_summary(text)
        else:
            summary = ""
        if summary:
            hints.append("项目元数据 %s：%s" % (label, _scrub_secrets(_redact(summary))[:MAX_SNIPPET]))
    return hints


def probe_item(item, apps=None):
    """返回本地证据线索字符串列表。"""
    path = str(item.get("path") or "")
    raw_name = str(item.get("name") or "")
    if "/" in raw_name:
        name = raw_name.rsplit("/", 1)[-1]
    elif raw_name:
        name = raw_name
    else:
        name = os.path.basename(path.rstrip(os.sep)) if path else ""
    if name.endswith(".savedState"):
        name = name[:-len(".savedState")]
    if name.endswith(".plist"):
        name = name[:-len(".plist")]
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
        hints.extend(_metadata_hints(path))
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
    if "/" in base:
        base = base.rsplit("/", 1)[-1]
    base = base.rstrip("/")
    probe = base
    if probe.endswith(".savedState"):
        probe = probe[:-len(".savedState")]
    if probe.endswith(".plist"):
        probe = probe[:-len(".plist")]
    if probe.lower().startswith("group."):
        probe = probe.split(".", 1)[1]
    elif re.match(r"^[A-Z0-9]{10}\.", probe):
        probe = probe.split(".", 1)[1]
    m = _REVERSE_DNS_RE.match(probe)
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
        platform_tail = tail_display.lower() in {"mac", "macos", "desktop", "client", "app", "ios", "mobile", "server"}
        if platform_tail:
            display_name = vendor
            owner = "「%s」相关应用/游戏" % vendor
            tail_note = "末段「%s」表示这是该厂商的 macOS/客户端版本；" % tail_display
        else:
            display_name = tail_display
            owner = "「%s」相关应用/游戏" % tail_display
            tail_note = "末段「%s」是应用或组件名；" % tail_display
        purpose = ("这是 bundle id 为 %s 的应用或游戏「%s」在本机的数据/缓存目录；目录名遵循反向域名格式，"
                   "前缀 %s.%s 是开发者标识，%s%s"
                   % (base, display_name, tld, vendor, tail_note, listing_part))
        basis = ("目录名本身是应用包标识（bundle id）：%s；%s前缀 %s.%s 是开发者标识。"
                 % (base, tail_note, tld, vendor))
        conf = "medium" if has_cjk or len(display_name) >= 4 else "low"
    return {
        "owner": owner, "confidence": conf, "basis": basis, "purpose": purpose,
        "source": "reverseDns", "bundleId": base,
    }


def _build_attribution(item, apps, hints):
    """结合本机应用匹配、配置字段、目录名约定给出确定的归属候选。"""
    path = str(item.get("path") or "")
    raw_name = str(item.get("name") or "")
    if "/" in raw_name:
        name = raw_name.rsplit("/", 1)[-1]
    elif raw_name:
        name = raw_name
    else:
        name = os.path.basename(path.rstrip(os.sep)) if path else ""
    if name.endswith(".savedState"):
        name = name[:-len(".savedState")]
    if name.endswith(".plist"):
        name = name[:-len(".plist")]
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
    # 子目录里的 .app/.bundle Info.plist 是最强证据：直接给出应用名和 bundle id
    for hint in hints or []:
        if not hint.startswith("应用元数据 "):
            continue
        body = hint.split("：", 1)[-1]
        name_m = re.search(r"应用名=([^；]+)", body)
        bid_m = re.search(r"bundle id=([^；]+)", body)
        if name_m:
            owner = name_m.group(1).strip()
            if owner:
                basis = "目录内应用元数据 %s" % hint.split("：", 1)[0].replace("应用元数据 ", "", 1)
                if bid_m:
                    basis += "，bundle id：%s" % bid_m.group(1).strip()
                listing_part = ("目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])) if listing else ""
                return {
                    "owner": owner, "confidence": "high",
                    "basis": basis,
                    "purpose": "这是「%s」在本机生成或使用的数据/配置目录。%s" % (owner, listing_part),
                    "source": "metadata", "bundleId": bid_m.group(1).strip() if bid_m else "",
                }
    # 项目元数据（package.json / pyproject.toml / Cargo.toml / go.mod / composer.json）
    for hint in hints or []:
        if not hint.startswith("项目元数据 "):
            continue
        body = hint.split("：", 1)[-1]
        nm = re.search(r"(?:^|；)(?:name|module)=([^；]+)", body)
        if not nm:
            continue
        owner = nm.group(1).strip()
        low = owner.lower()
        if not owner or low in {"app", "client", "desktop", "server", "main", "src", "web", "www", "test", "demo"}:
            continue
        desc_m = re.search(r"description=([^；]+)", body)
        fname = hint.split("：", 1)[0].replace("项目元数据 ", "", 1)
        purpose = "这是开源/本地项目「%s」的本地数据、构建或依赖目录。" % owner
        if desc_m:
            purpose += "项目自述：%s。" % desc_m.group(1).strip()[:100]
        listing_part = ("目录内可见 %s 等条目。" % "、".join(listing.split("、")[:6])) if listing else ""
        return {
            "owner": owner, "confidence": "medium",
            "basis": "目录内项目元数据 %s：%s" % (fname, body[:160]),
            "purpose": purpose + listing_part,
            "source": "metadata", "bundleId": "",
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


def _normalize_alias(text):
    norm = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(text or "").lower())
    for suffix in ("桌面客户端", "客户端", "桌面端", "mac客户端", "macos", "mac", "desktop", "client"):
        if norm.endswith(suffix) and len(norm) > len(suffix) + 1:
            norm = norm[:-len(suffix)]
            break
    return norm


def _owner_aliases(owner):
    text = str(owner or "").strip()
    parts = [text]
    m = re.match(r"^(.*?)[（(](.*?)[）)]", text)
    if m:
        parts.append(m.group(1))
        inner = m.group(2)
        parts.extend(re.split(r"[/,，、]", inner))
    out = []
    for p in parts:
        key = _normalize_alias(p)
        if len(key) >= 2 and key not in out:
            out.append(key)
    return out


def _match_owner_to_app(owner, apps):
    """按软件名/别名严格匹配已安装应用，避免「微信开发者工具」误配到 WeChat。"""
    aliases = _owner_aliases(owner)
    if not aliases:
        return None
    for app in apps or []:
        name_key = app.get("nameKey") or ""
        if not name_key:
            continue
        for alias in aliases:
            if alias == name_key:
                return app
            if len(alias) >= 3 and alias in name_key:
                return app
            if len(name_key) >= 4 and alias.endswith(name_key):
                return app
    return None


def _installation_status(attr, apps):
    """描述归属软件在本机的安装状态，帮助判断是仍在使用的软件数据还是卸载残留。"""
    src = str(attr.get("source") or "")
    owner = str(attr.get("owner") or "")
    bid = str(attr.get("bundleId") or "")
    if "macOS 系统组件" in owner or bid.lower().startswith("com.apple."):
        return {"state": "system", "note": "macOS 系统自带组件，不属于第三方已安装应用。"}
    if src == "metadata":
        return {"state": "project", "note": "来自目录内的项目/应用元数据，不是通过已安装应用列表匹配，可能来自源码项目或便携应用。"}
    if src == "installedApp":
        for app in apps or []:
            if (bid and (app.get("bundleId") == bid or app.get("bundleKey") == re.sub(r"[^a-z0-9]+", "", bid.lower()))):
                return {"state": "installed", "note": "本机已安装「%s」：%s" % (app.get("name"), app.get("path") or "")}
        # bundleId 为空或没对上时按名称匹配
        matched = match_installed_apps(owner, apps or [])
        if matched:
            app = matched[0][0]
            return {"state": "installed", "note": "本机已安装「%s」：%s" % (app.get("name"), app.get("path") or "")}
        return {"state": "installed", "note": "归属来自本机已安装应用匹配，但当前安装列表里没有再次匹配到同名应用。"}
    if bid:
        bid_key = re.sub(r"[^a-z0-9]+", "", bid.lower())
        for app in apps or []:
            if app.get("bundleId") == bid or (app.get("bundleKey") and app.get("bundleKey") == bid_key):
                return {"state": "installed", "note": "本机已安装「%s」：%s" % (app.get("name"), app.get("path") or "")}
    app = _match_owner_to_app(owner, apps or [])
    if app:
        return {"state": "installed", "note": "本机已安装匹配应用「%s」：%s" % (app.get("name"), app.get("path") or "")}
    return {"state": "not_found", "note": "本机已安装应用列表里没有找到同名软件，可能已卸载、名称不同，或它来自命令行/开发工具。"}


ADVICE_BY_STATE = {
    "not_found": "可能已卸载：先确认不再需要该软件，并备份重要数据后再清理；不要直接删除不确定的文件。",
    "installed": "软件仍已安装：建议保留，除非已确认不再使用；清理可能丢失登录状态、配置或聊天记录。",
    "system": "macOS 系统组件：请保留，不要手动删除。",
    "project": "来自项目或便携应用元数据：确认该项目/应用是否还在使用，再决定是否保留。",
    "unknown": "归属尚未确认：建议保留，并先查明来源。",
}


def advice_for_state(state):
    return ADVICE_BY_STATE.get(str(state or ""), ADVICE_BY_STATE["unknown"])


def annotate_installation(item, apps=None):
    attr = item.get("attributionHint") if isinstance(item.get("attributionHint"), dict) else None
    if not attr or not attr.get("owner"):
        return item
    try:
        st = _installation_status(attr, apps or [])
        st["advice"] = advice_for_state(st.get("state"))
        attr["installStatus"] = st
    except Exception:  # noqa: BLE001
        pass
    return item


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
        annotate_installation(item, apps or [])
    evidence = item.get("evidence")
    if not isinstance(evidence, list):
        evidence = [str(evidence)] if evidence else []
    for h in reversed(hints):
        if h not in evidence:
            evidence.insert(0, h)
    item["evidence"] = evidence[:20]
    return item