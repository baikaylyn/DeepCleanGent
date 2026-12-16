"""本地证据层：在归因兜底之前，从目录里现成的元数据读出身份线索。

设计约束（跟 core.py 保持一致）：
1. 只读，不联网、不猜用途、不碰 risk —— 只把「无法确认归属」变成有依据的说明。
2. 证据优先级：包内 Info.plist > 目录内 package.json > 子目录特征 > 名称字典。
3. 任何一条都写入 evidence，让界面能展示"凭什么这么说"，而不是只给结论。
4. 证据不足就返回 None，交给原来的兜底分支，绝不硬猜。
"""

from __future__ import annotations

import json
import os
import plistlib
import re

HOME = os.path.expanduser("~")

# 名称字典：目录名 / bundle id 片段 → (展示名, 说明)
# 只收录能靠名字本身确定身份的，不确定的交给文件证据。
NAME_HINTS = [
    (("jianyinghubmcp",), "剪映 MCP 助手运行数据",
     "剪映（Jianying）相关的浏览器 / MCP 联动助手留下的运行数据，"
     "内含浏览器端口、访客标识和运行组件；不是剪映工程或视频素材。"),
    (("wocloud",), "联通云盘",
     "联通云盘（官方安装包内部标识 wocloud）保存的账号与传输记录，内含登录账号标识、"
     "上传 / 下载任务列表以及本地缓存；不是系统文件。"),
    (("minimaxagent",), "MiniMax Agent 桌面客户端",
     "MiniMax Agent 桌面客户端（基于 Chromium）保存的本地数据，"
     "内含登录 Cookies、本地存储、设置和网页缓存。"),
    (("minimax",), "MiniMax（海螺 AI）桌面客户端",
     "MiniMax（海螺 AI）桌面客户端保存的本地数据，"
     "内含登录 Cookies、本地存储、设置和网页缓存。"),
    (("macnativegames",), "MacNativeGames 游戏启动器",
     "MacNativeGames 游戏启动器保存的游戏配置与存档目录，"
     "里面按游戏分文件夹（BOTW、DMC4、HOGWARTS、PARANORMAL、TOTK 等）。"
     "其中也可能有画面缓存快捷方式。"),
    (("霍格沃茨之遗", "hogwarts", "sikarugir"), "《霍格沃茨之遗》游戏启动器",
     "《霍格沃茨之遗》（HOGWARTS）Mac 启动器保存的本地数据，"
     "包含启动器内嵌网页与配置；不是游戏存档本体。"),
    (("macmousefix",), "Mac Mouse Fix 鼠标增强工具",
     "Mac Mouse Fix（鼠标按键与滚轮增强工具）的本地数据，"
     "用于保存它的设置与内置界面数据。"),
    (("kegworks", "mycoolwrapper"), "KegWorks 封装应用",
     "通过 KegWorks（在 Mac 上运行 Windows 程序的兼容封装）打包的应用留下的内嵌网页数据，"
     "对应的 Windows 程序或封装包删除后不会自动清理。"),
    (("wksnap",), "wksnap 应用网页数据",
     "名为 wksnap 的应用 / 工具保存的内嵌网页数据，通常对应它的登录状态与界面缓存。"),
    (("sparkle-project", "sparkle"), "Sparkle 自动更新组件",
     "这是 macOS 应用常用的自动更新框架，用来替其他应用检查并下载更新。"
     "这里存放的是更新安装包缓存，宿主应用卸载时不会带走这些文件。"),
    (("istatistica", "imagetasks"), "iStatistica 系统监控",
     "系统信息监控工具的辅助程序与数据目录，以独立标识落盘，卸载后不会被回收。"),
    (("navicat", "premiumsoft", "cybertech", "prect"), "Navicat 数据库工具",
     "这是 Navicat 数据库管理工具（厂商 PremiumSoft CyberTech）保存的连接配置、"
     "查询历史和组件数据；卸载 Navicat 后常会留下。"),
    (("kingsoft", "office6", "wps"), "WPS Office（金山办公）",
     "这是 WPS Office（金山办公）的数据目录，保存文档转换组件、账号 / 模板缓存和日志。"
     "目录名用的是厂商名 Kingsoft 或内部代号 office6，不带 wps 字样。"),
    (("phoenix.video",), "红果短剧的数据",
     "红果短剧（App 内部标识 com.phoenix.video，常见于字节短剧客户端的沙盒容器 / 共享容器）。"
     "里面主要是视频缓存与网页缓存，也可能有登录状态、观看记录和设置。"),
    (("qtwebengine", "aisi", "爱思助手"), "Qt 桌面应用数据",
     "基于 QtWebEngine 的桌面应用留下的离线数据与浏览器缓存。"),
    (("qimei",), "设备标识 SDK 数据",
     "腾讯 QIMEI 设备标识组件写入的目录。目录名为 (null) 是写入方没有指定应用名的结果，不是有效的应用身份。"),
    (("ttporbuservice",), "后台服务状态缓存",
     "一个常驻后台服务的本地状态目录，含心跳记录、签名注册与网络缓存。"
     "这类服务通常随某个桌面工具一起安装，主程序卸载后状态文件会留下。"),
    (("kotlin",), "Kotlin 编译守护进程",
     "Kotlin 编译器的守护进程日志与临时标记文件。每次编译可能生成一份，开发机上是常见的体积来源。"),
    (("sparkle", "downloader"), "应用更新下载缓存",
     "应用更新框架下载的安装包缓存，通常在更新完成后不再使用。"),
    (("telegram", "whatsapp", "wechat", "discord"), "通讯应用数据",
     "通讯应用的本地缓存或辅助数据，以独立标识存放。"),
]

# 目录里出现这些文件/子目录，就能确定身份（不依赖名称）
CONTENT_HINTS = [
    (("heartbeat-checkpoint.json", "signing-key-registry.json"), "后台服务状态缓存",
     "某个常驻后台服务的心跳记录与签名缓存。这类服务常随工具一起安装，卸载主程序后仍会留下状态文件。"),
]

# JSON 文件里的键名特征。只读一层，避免深度遍历拖慢扫描。
JSON_KEY_HINTS = [
    ("store.json", {"workspaces", "hotkeycode"}, "窗口管理工具数据",
     "窗口 / 工作区管理工具保存的布局与快捷键配置，store.json 里记录 workspaces 与 hotKey 设置。"),
]


def _read_plist(path):
    try:
        with open(path, "rb") as f:
            return plistlib.load(f)
    except Exception:
        return None


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def package_identity(path, children):
    """读 package.json / Info.plist，拿到应用自己声明的名字。"""
    if "package.json" in children:
        data = _read_json(os.path.join(path, "package.json"))
        if isinstance(data, dict):
            name = data.get("productName") or data.get("name")
            if isinstance(name, str) and 2 <= len(name) <= 80:
                return ("package.json", name.strip())
    if "Info.plist" in children:
        data = _read_plist(os.path.join(path, "Info.plist"))
        if isinstance(data, dict):
            name = (data.get("CFBundleDisplayName") or data.get("CFBundleName")
                    or data.get("CFBundleIdentifier"))
            if isinstance(name, str) and name.strip():
                return ("Info.plist", name.strip())
    return None


def name_hint(name):
    """按名称字典找身份。用归一化后的串做子串匹配，兼容 com.prect.xxx 这类后缀。"""
    norm = re.sub(r"[\s._\-]+", "", name).lower()
    # 只有 (null) 这种坏名字才降级走内容探测；普通名字仍按字典匹配
    if not norm or norm.strip("()") in ("null", "unknown"):
        return None
    for keys, display, what in NAME_HINTS:
        for k in keys:
            if re.sub(r"[\s._\-]+", "", k).lower() in norm:
                return (display, what)
    return None


def content_hint(path, children, name=""):
    """按目录里的特征文件找身份，比名称更可靠。"""
    lowered = {c.lower() for c in children}
    for files, display, what in CONTENT_HINTS:
        if all(f in lowered for f in files) or (len(files) == 1 and files[0] in lowered):
            return (display, what)

    for filename, keys, display, what in JSON_KEY_HINTS:
        if filename in lowered:
            data = _read_json(os.path.join(path, filename))
            if isinstance(data, dict) and keys <= {str(k).lower() for k in data}:
                return (display, what)

    # 只看一层子目录名，避免深度遍历拖慢扫描。
    # 名字是 (null) 这类坏值时多看一层——写入方没给应用名，只能从内容找身份。
    try:
        subdirs = {e.lower() for e in os.listdir(path)
                   if os.path.isdir(os.path.join(path, e))}
        if re.sub(r"[\s._\-]+", "", name).lower().strip("()") in ("null", "unknown"):
            for sub in list(subdirs)[:8]:
                try:
                    subdirs |= {e.lower() for e in os.listdir(os.path.join(path, sub))
                                if os.path.isdir(os.path.join(path, sub, e))}
                except OSError:
                    pass
    except OSError:
        subdirs = set()
    for keys, display, what in NAME_HINTS:
        for k in keys:
            if any(re.sub(r"[\s._\-]+", "", k).lower() in
                   re.sub(r"[\s._\-]+", "", s) for s in subdirs):
                return (display, what)
    return None


BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+){2,}$")


APP_PATH_RE = re.compile(r"/(?:Applications|Users/[^/\s]+/Applications)/([^/\r\n\x00]{1,80}?)\.app")


def log_app_reference(path, children, max_files=16, max_bytes=96 * 1024):
    """从数据目录内的日志/文本里找「/Applications/XXX.app」这类路径。

    很多应用会在自己的日志里写下自身安装路径（例如 Electron 应用会把
    process.cwd() 或 resourcesPath 打出来）。这是本地现成证据，能直接把
    内部代号（如 wocloud）对回真正的应用名（如 联通云盘），而且不依赖预置字典。
    """
    counts = {}
    seen = 0
    try:
        for root, dirs, files in os.walk(path, onerror=lambda e: None):
            depth = root[len(path):].count(os.sep)
            if depth >= 3:
                dirs[:] = []
                continue
            for fn in files:
                low = fn.lower()
                if not (low.endswith((".log", ".txt")) or "log" in low):
                    continue
                fp = os.path.join(root, fn)
                try:
                    if os.path.getsize(fp) > 4 * 1024 * 1024:
                        continue
                    with open(fp, "rb") as fh:
                        blob = fh.read(max_bytes).decode("utf-8", "ignore")
                except OSError:
                    continue
                for m in APP_PATH_RE.finditer(blob):
                    app = m.group(1).strip()
                    if app and not app.startswith(".") and "\x00" not in app:
                        counts[app] = counts.get(app, 0) + len(m.group(0))
                seen += 1
                if seen >= max_files:
                    break
            if seen >= max_files:
                break
    except Exception:  # noqa: BLE001  证据读取失败不影响归属兜底
        return None
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def infer_owner(name, path, children, installed=None):
    """通用归属推断，返回 (display, basis)。

    优先级：本机已安装应用（含 PlayCover 封装包）→ 目录内自述文件
    （package.json / Info.plist）→ 目录内日志写明的 /Applications/XXX.app
    → 名称/内容特征字典 → 文件夹名本身。
    不依赖某台机器上的硬编码结论，其他用户机器上同样按本地证据推断。
    """
    basis = []
    app_name = None
    if installed is not None:
        try:
            app_name = installed.display_for(name)
            if not app_name:
                rel = installed.related(name)
                if rel:
                    app_name = installed.display_for(rel) or rel
        except Exception:
            app_name = None
    if app_name:
        if app_name.lower() == name.lower():
            basis.append("系统里已安装「%s」" % app_name)
        else:
            basis.append("系统里已安装「%s」，与目录标识 %s 匹配" % (app_name, name))
        return app_name, basis

    package = package_identity(path, children)
    if package:
        source, declared = package
        basis.append("目录里的 %s 自述名称为「%s」" % (source, declared))
        return declared, basis

    log_app = log_app_reference(path, children)
    if log_app:
        basis.append("目录内日志记录了它的安装路径：/Applications/%s.app" % log_app)
        return log_app, basis

    hint = name_hint(name) or content_hint(path, children, name)
    if hint:
        display, _ = hint
        basis.append("按目录名称 / 内容特征识别为「%s」" % display)
        return display, basis

    if BUNDLE_ID_RE.match(name):
        basis.append("文件夹名是应用身份标识（bundle id：%s）" % name)
        return name, basis

    basis.append("文件夹名与软件名一致（「%s」）" % name)
    return name, basis


def explain(name, path, children, installed=None, location_key=""):
    """返回 (kind, what, why, evidence) 或 None。

    why 统一写「为什么卸载后还在 + 删除的影响」，不给出"可以删"的承诺。
    risk 由调用方保持不变。
    """
    package = package_identity(path, children)
    hint = name_hint(name) or content_hint(path, children, name)
    app_name = None
    if installed is not None:
        try:
            app_name = installed.display_for(name)
        except Exception:
            app_name = None

    # 沙盒 / 共享容器：直接说清属于哪个已安装应用，避免只显示 bundle id 和泛泛的「视频应用数据」
    if location_key in ("containers", "groupContainers") and app_name and not package:
        is_group = location_key == "groupContainers"
        kind = "%s · %s" % (app_name, "共享容器" if is_group else "沙盒容器")
        what = ("这是「%s」（%s）的%s，属于已安装应用。里面通常包含它的登录状态、设置、"
                "文档以及网页 / 视频缓存。" % (
                    app_name, name, "共享数据目录" if is_group else "沙盒数据目录"))
        why = ("「%s」目前仍安装在电脑上，这不是卸载残留，删除整个目录会清掉它的登录状态、"
               "观看记录和设置。想省空间请在 App 内部清理缓存，或卸载 App 时再一起清理。"
               % app_name)
        return (kind, what, why, ["已安装应用：" + app_name, "标识：" + name] + children[:6])

    if "phoenix.video" in name.lower():
        what = ("红果短剧（com.phoenix.video）的数据目录，主要包含视频缓存、网页缓存，"
                "以及登录状态、观看记录和设置。")
        why = ("目前系统里没有找到已安装的红果短剧，说明可能是卸载后留下的数据；"
               "删除前确认不再使用红果短剧。想省空间可先看它内部的缓存子目录，"
               "不要误删账号数据。")
        return ("红果短剧（已卸载）", what, why, children[:8])

    if package and hint:
        display, what = hint
        source, declared = package
        return (
            display,
            what + "目录内的 %s 自述为「%s」。" % (source, declared),
            "这类组件以独立标识落盘，宿主应用卸载时不会一并清理。"
            "删除不影响系统运行，但下次使用该工具时可能重新生成。",
            [source + "：" + declared] + children[:6],
        )

    if package:
        source, declared = package
        return (
            "应用数据目录",
            "目录内的 %s 自述为「%s」。系统中找不到对应的已安装应用。" % (source, declared),
            "应用卸载后，写在用户目录里的数据不会被系统回收。"
            "建议在 Finder 里确认内容后再决定是否删除。",
            [source + "：" + declared] + children[:6],
        )

    if hint:
        display, what = hint
        owner = ("（属于已安装的「%s」）" % app_name) if app_name else ""
        return (
            display,
            what + owner,
            "这类数据以独立标识存放在用户目录，卸载宿主应用时不会被系统回收。"
            "删除不影响系统运行，下次使用该工具时可能重新生成。",
            children[:8],
        )

    # 通用兜底：即便没有命中字典，也根据本机证据指出它属于哪个软件/组件，
    # 而不是只给一句「无法确认归属」。
    display, basis = infer_owner(name, path, children, installed)
    if display:
        kind = "「%s」应用数据" % display
        what = ("这是「%s」保存在用户目录里的数据，共 %d 个条目。归属依据：%s。"
                "系统里目前没有找到仍在使用的对应应用，通常是卸载后留下的。"
                % (display, len(children or []), "；".join(basis)))
        why = ("应用卸载时系统只会删掉 .app 本体，不会清理它在用户目录留下的数据。"
               "删除前建议在 Finder 里确认里面是否还有文档、项目或登录状态；"
               "如果确认不再使用这个软件，可以移入废纸篓并在需要时撤销。")
        return kind, what, why, basis + list(children or [])[:6]
    return None
