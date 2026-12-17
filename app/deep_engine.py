"""DeepCleanGent 扫描编排：复用 ClearGent 内核 + 隐藏目录深挖 + 知识库匹配。"""

from __future__ import annotations

import os
import re
import time

import core
import history
import large
import local_evidence

HOME = core.HOME

HIDDEN_SKIP = {
    ".Trash", ".Trashes", ".Spotlight-V100", ".fseventsd",
    ".DocumentRevisions-V100", ".TemporaryItems", ".ssh", ".gnupg", ".git",
    ".DS_Store", ".CFUserTextEncoding", ".localized", ".Trash-1000",
}
HIDDEN_MIN_BYTES = 30 * 1024 * 1024
CACHES_MIN_BYTES = 1 * 1024 * 1024
CACHES_LIMIT = 20
APP_SUPPORT_MIN_BYTES = 1 * 1024 * 1024
APP_SUPPORT_LIMIT = 20
APP_SUPPORT_DIR_SECONDS = 0.8
APP_SUPPORT_TOTAL_SECONDS = 10.0
CONTAINERS_MIN_BYTES = 1 * 1024 * 1024
CONTAINERS_LIMIT = 15
CONTAINER_DIR_SECONDS = 0.5
CONTAINER_TOTAL_SECONDS = 8.0
LIBRARY_EXTRAS_MIN_BYTES = 1 * 1024 * 1024
LIBRARY_EXTRAS_LIMIT = 20
LIBRARY_EXTRAS_DIR_SECONDS = 0.5
LIBRARY_EXTRAS_TOTAL_SECONDS = 8.0
PREFERENCES_MIN_BYTES = 8 * 1024
PREFERENCES_LIMIT = 20


def _hidden_item(entry, size):
    path = os.path.join(HOME, entry)
    known = large.HIDDEN_DIR_INFO.get(entry) or large._hidden_dir_attribution(entry, path, size)
    if known:
        owner, kind_name, what, why = known
        kind = kind_name
        what_text = (what + " 整个目录目前占 %s。" % large._human(size)) if "目前占" not in what else what
        why_text = why
        confidence = "high"
        related = owner
    else:
        kind = "隐藏目录（占用）"
        what_text = (
            "这是主目录下的隐藏目录「%s」，整体占用 %s。隐藏目录常被开发工具、"
            "运行时或应用当作数据目录；单凭目录名还不能确定具体生成者。"
            % (entry, large._human(size))
        )
        why_text = (
            "可能是开发工具、运行时或应用的数据目录。删除会整个目录进废纸篓、"
            "可恢复，但可能影响依赖它的工具或丢失数据；确认不是自己在用的目录再动手。"
        )
        confidence = "low"
        related = ""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    return {
        "id": path,
        "name": entry,
        "path": path,
        "location": "homeHidden",
        "locationTitle": "主目录隐藏目录",
        "locationShort": "隐藏目录",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": kind,
        "whatItIs": what_text,
        "whyLeft": why_text,
        "confidence": confidence,
        "relatedApp": related,
        "evidence": ["%s · 目录汇总" % large._human(size), entry],
    }


def scan_hidden_dirs(limit=40):
    """只统计主目录顶层隐藏目录（跳过隐私/系统目录），按体积取最大的若干项。"""
    out = []
    try:
        names = sorted(os.listdir(HOME))
    except OSError:
        return out
    for entry in names:
        if not entry.startswith(".") or entry in HIDDEN_SKIP:
            continue
        path = os.path.join(HOME, entry)
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        try:
            size = core.directory_size(path)
        except Exception:  # noqa: BLE001
            continue
        if size >= HIDDEN_MIN_BYTES:
            out.append((entry, size))
    out.sort(key=lambda x: -x[1])
    return [_hidden_item(entry, size) for entry, size in out[:limit]]


def _cache_item(entry, size, path, root=None):
    root = root or os.path.join(HOME, "Library", "Caches")
    rel = os.path.relpath(path, os.path.dirname(root))
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    return {
        "id": path,
        "name": "Caches/" + entry,
        "path": path,
        "location": "libraryCaches",
        "locationTitle": "Library/Caches 应用缓存",
        "locationShort": "应用缓存",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": "应用缓存目录",
        "whatItIs": (
            "这是 ~/Library/Caches 下的缓存目录「%s」，占用 %s。通常是应用或系统组件为加速访问"
            "生成的临时数据，不属于用户文档。" % (entry, large._human(size))
        ),
        "whyLeft": (
            "由对应应用在运行或更新时自动创建；部分缓存会被应用自动清理，"
            "卸载应用后也可能继续残留。"
        ),
        "confidence": "low",
        "relatedApp": "",
        "evidence": ["%s · 目录汇总" % large._human(size), rel],
    }


def scan_library_caches(root=None, limit=CACHES_LIMIT, min_bytes=CACHES_MIN_BYTES):
    """只读统计 ~/Library/Caches 顶层子目录，按体积取最大的若干项。"""
    root = root or os.path.join(HOME, "Library", "Caches")
    if not os.path.isdir(root) or os.path.islink(root):
        return []
    found = []
    try:
        with os.scandir(root) as it:
            entries = [e for e in it if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for e in entries:
        try:
            size = core.directory_size(e.path)
        except Exception:  # noqa: BLE001
            continue
        if size >= min_bytes:
            found.append((e.name, size, e.path))
    found.sort(key=lambda x: -x[1])
    return [_cache_item(name, size, path, root=root) for name, size, path in found[:limit]]



def _app_support_item(entry, size, path, root=None, truncated=False, files=0):
    root = root or os.path.join(HOME, "Library", "Application Support")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    if truncated:
        size_text = "快速估算约 %s（%d 个文件，已到遍历上限）" % (large._human(size), files)
    else:
        size_text = "%s · 目录汇总" % large._human(size)
    what = (
        "这是 ~/Library/Application Support 下的应用数据目录「%s」，当前占用 %s。"
        "这类目录通常由某个软件保存配置、登录状态、数据库或运行数据，不属于用户文档。"
        % (entry, large._human(size))
    )
    return {
        "id": path,
        "name": "Application Support/" + entry,
        "path": path,
        "location": "libraryAppSupport",
        "locationTitle": "Library/Application Support 应用数据",
        "locationShort": "应用数据",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": "应用数据目录",
        "whatItIs": what,
        "whyLeft": "由对应软件在本机运行时创建；卸载软件后可能继续残留。本软件只读分析，不会自动删除。",
        "confidence": "low",
        "relatedApp": "",
        "evidence": [size_text, path],
        "sizeTruncated": bool(truncated),
    }


def scan_app_support(root=None, limit=APP_SUPPORT_LIMIT, min_bytes=APP_SUPPORT_MIN_BYTES):
    """只读统计 ~/Library/Application Support 顶层子目录，按有上限的快速估算取最大的若干项。"""
    root = root or os.path.join(HOME, "Library", "Application Support")
    if not os.path.isdir(root) or os.path.islink(root):
        return []
    found = []
    try:
        with os.scandir(root) as it:
            entries = [e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return []
    deadline = time.monotonic() + APP_SUPPORT_TOTAL_SECONDS
    for e in entries:
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        try:
            size, files, truncated = _fast_dir_stats(
                e.path,
                max_files=12000,
                max_depth=4,
                max_seconds=min(APP_SUPPORT_DIR_SECONDS, remaining),
            )
        except Exception:  # noqa: BLE001
            continue
        if size >= min_bytes:
            found.append((e.name, size, e.path, truncated, files))
    found.sort(key=lambda x: -x[1])
    return [
        _app_support_item(name, size, path, root=root, truncated=truncated, files=files)
        for name, size, path, truncated, files in found[:limit]
    ]


def _uuid_like(name):
    return bool(re.match(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$", name or ""))


def _container_item(entry, size, path, root=None, truncated=False, files=0, group=False):
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    if truncated:
        size_text = "快速估算约 %s（%d 个文件，已到遍历上限）" % (large._human(size), files)
    else:
        size_text = "%s · 目录汇总" % large._human(size)
    if group:
        folder = "Group Containers"
        location = "libraryGroupContainers"
        location_title = "Library/Group Containers 应用共享容器"
        location_short = "共享容器"
        kind = "应用共享容器"
        what = (
            "这是 ~/Library/Group Containers 下的应用共享容器「%s」，当前占用 %s。"
            "通常由同一开发者的多个应用或主程序与扩展共享数据（配置、登录状态、数据库等）使用。"
            % (entry, large._human(size))
        )
    else:
        folder = "Containers"
        location = "libraryContainers"
        location_title = "Library/Containers 沙盒应用容器"
        location_short = "沙盒容器"
        kind = "沙盒应用容器"
        what = (
            "这是 ~/Library/Containers 下的沙盒应用数据容器「%s」，当前占用 %s。"
            "某个开启了 macOS 沙盒的应用把配置、缓存、数据库放在这个独立容器里；"
            "目录名通常是该应用的包标识（bundle id）。"
            % (entry, large._human(size))
        )
    return {
        "id": path,
        "name": folder + "/" + entry,
        "path": path,
        "location": location,
        "locationTitle": location_title,
        "locationShort": location_short,
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": kind,
        "whatItIs": what,
        "whyLeft": "由对应应用运行时由 macOS 或应用自身创建；卸载应用后可能继续残留。本软件只读分析，不会自动删除。",
        "confidence": "low",
        "relatedApp": "",
        "evidence": [size_text, path],
        "sizeTruncated": bool(truncated),
    }


def _scan_container_root(root, limit, min_bytes, group=False):
    if not os.path.isdir(root) or os.path.islink(root):
        return []
    found = []
    try:
        with os.scandir(root) as it:
            entries = [e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return []
    deadline = time.monotonic() + CONTAINER_TOTAL_SECONDS
    for e in entries:
        # 纯 UUID 的沙盒容器目录名不含应用信息，元数据又通常受系统保护，读不出归属，直接跳过
        if not group and _uuid_like(e.name):
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        try:
            size, files, truncated = _fast_dir_stats(
                e.path, max_files=8000, max_depth=3,
                max_seconds=min(CONTAINER_DIR_SECONDS, remaining),
            )
        except Exception:  # noqa: BLE001
            continue
        if size >= min_bytes:
            found.append((e.name, size, e.path, truncated, files))
    found.sort(key=lambda x: -x[1])
    return [
        _container_item(name, size, path, root=root, truncated=truncated, files=files, group=group)
        for name, size, path, truncated, files in found[:limit]
    ]


def scan_library_containers(root=None, limit=CONTAINERS_LIMIT, min_bytes=CONTAINERS_MIN_BYTES):
    """只读统计 ~/Library/Containers 顶层沙盒容器（跳过无名称的 UUID 目录与隐藏目录）。"""
    root = root or os.path.join(HOME, "Library", "Containers")
    return _scan_container_root(root, limit, min_bytes, group=False)


def scan_group_containers(root=None, limit=CONTAINERS_LIMIT, min_bytes=CONTAINERS_MIN_BYTES):
    """只读统计 ~/Library/Group Containers 顶层共享容器。"""
    root = root or os.path.join(HOME, "Library", "Group Containers")
    return _scan_container_root(root, limit, min_bytes, group=True)


LIBRARY_EXTRA_ROOTS = (
    ("Logs", "应用日志目录", "应用或系统组件写下的运行日志、崩溃记录与调试输出"),
    ("HTTPStorages", "应用网络缓存目录", "应用通过系统网络组件保存的缓存、Cookie 或请求数据（bundle id 目录）"),
    ("WebKit", "WebKit 应用数据目录", "使用系统 WebKit 内核的应用保存的网页缓存、Cookie 或本地存储（bundle id 目录）"),
    ("Saved Application State", "窗口恢复状态目录", "应用退出时保存的窗口与界面恢复状态（通常以 .savedState 结尾）"),
)
_LIBRARY_EXTRA_META = {name: (kind, desc) for name, kind, desc in LIBRARY_EXTRA_ROOTS}


def _library_extra_item(root_name, entry, size, path, truncated=False, files=0):
    kind, desc = _LIBRARY_EXTRA_META.get(root_name, ("Library 应用残留", "应用或系统组件保存的数据"))
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    if truncated:
        size_text = "快速估算约 %s（%d 个文件，已到遍历上限）" % (large._human(size), files)
    else:
        size_text = "%s · 目录汇总" % large._human(size)
    return {
        "id": path,
        "name": root_name + "/" + entry,
        "path": path,
        "location": "libraryExtras",
        "locationTitle": "Library 其他应用残留（Logs / HTTPStorages / WebKit / Saved Application State）",
        "locationShort": "其他残留",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": kind,
        "whatItIs": (
            "这是 ~/Library/%s 下的「%s」，当前占用 %s。这里通常是%s。"
            % (root_name, entry, large._human(size), desc)
        ),
        "whyLeft": "由对应应用或系统组件运行时自动创建；应用卸载后可能继续残留。本软件只读分析，不会自动删除。",
        "confidence": "low",
        "relatedApp": "",
        "evidence": [size_text, path],
        "sizeTruncated": bool(truncated),
    }


def scan_library_extras(roots=None, limit=LIBRARY_EXTRAS_LIMIT, min_bytes=LIBRARY_EXTRAS_MIN_BYTES):
    """只读统计 Logs / HTTPStorages / WebKit / Saved Application State 顶层子目录，按占用取最大的若干项。"""
    if roots is None:
        roots = [(name, os.path.join(HOME, "Library", name)) for name, _, _ in LIBRARY_EXTRA_ROOTS]
    found = []
    deadline = time.monotonic() + LIBRARY_EXTRAS_TOTAL_SECONDS
    for root_name, root in roots:
        if not os.path.isdir(root) or os.path.islink(root):
            continue
        try:
            with os.scandir(root) as it:
                entries = [e for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
        except OSError:
            continue
        for e in entries:
            remaining = deadline - time.monotonic()
            if remaining <= 0.05:
                break
            try:
                size, files, truncated = _fast_dir_stats(
                    e.path, max_files=8000, max_depth=3,
                    max_seconds=min(LIBRARY_EXTRAS_DIR_SECONDS, remaining),
                )
            except Exception:  # noqa: BLE001
                continue
            if size >= min_bytes:
                found.append((size, root_name, e.name, e.path, truncated, files))
    found.sort(key=lambda x: -x[0])
    return [
        _library_extra_item(root_name, entry, size, path, truncated=truncated, files=files)
        for size, root_name, entry, path, truncated, files in found[:limit]
    ]


def _preference_item(entry, size, path):
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    return {
        "id": path,
        "name": "Preferences/" + entry,
        "path": path,
        "location": "libraryPreferences",
        "locationTitle": "Library/Preferences 应用偏好设置",
        "locationShort": "偏好设置",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": "偏好设置文件",
        "whatItIs": (
            "这是 ~/Library/Preferences 下的偏好设置文件「%s」，大小 %s。它保存对应应用的设置项"
            "（开关、账户偏好、窗口位置等），是配置文件而不是缓存文件。"
            % (entry, large._human(size))
        ),
        "whyLeft": (
            "由对应应用通过 macOS 偏好设置系统写入；卸载应用后可能残留。"
            "删除会重置该应用的设置，本软件只读分析，不会自动删除。"
        ),
        "confidence": "low",
        "relatedApp": "",
        "evidence": ["%s · 文件大小" % large._human(size), path],
    }


def scan_preferences(root=None, limit=PREFERENCES_LIMIT, min_bytes=PREFERENCES_MIN_BYTES):
    """只读统计 ~/Library/Preferences 顶层 .plist 偏好设置文件，按体积取最大的若干项。"""
    root = root or os.path.join(HOME, "Library", "Preferences")
    if not os.path.isdir(root) or os.path.islink(root):
        return []
    found = []
    try:
        with os.scandir(root) as it:
            entries = [e for e in it if e.is_file(follow_symlinks=False) and e.name.endswith(".plist")]
    except OSError:
        return []
    for e in entries:
        try:
            size = e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
        if size >= min_bytes:
            found.append((e.name, size, e.path))
    found.sort(key=lambda x: -x[1])
    return [_preference_item(name, size, path) for name, size, path in found[:limit]]

EXTRA_SCAN_MAX_FILES = 20000
EXTRA_SCAN_MAX_DEPTH = 6
EXTRA_SCAN_MAX_SECONDS = 2.5
EXTRA_SCAN_TOTAL_SECONDS = 12.0
EXTRA_SKIP_EXACT = {"/", "/tmp", "/var", "/etc", "/private", "/private/tmp", "/private/var", "/private/etc", "/cores", "/Volumes"}
EXTRA_SKIP_PREFIXES = (
    "/System", "/private/tmp", "/private/var/folders", "/private/etc",
    "/dev", "/proc", "/sys",
)


def _extra_skip_reason(path):
    """系统目录/临时目录不该作为普通自选目录深度遍历，返回跳过原因。"""
    try:
        real = os.path.realpath(path)
    except OSError:
        real = path
    if real in EXTRA_SKIP_EXACT:
        return "系统或临时目录"
    for prefix in EXTRA_SKIP_PREFIXES:
        if real == prefix or real.startswith(prefix.rstrip("/") + "/"):
            return "系统或临时目录"
    return ""


def _fast_dir_stats(path, max_files=None, max_depth=None, max_seconds=None):
    """有上限的目录体积估算：超过文件数/深度/时间上限就停止深入并标记 truncated。"""
    max_files = EXTRA_SCAN_MAX_FILES if max_files is None else max_files
    max_depth = EXTRA_SCAN_MAX_DEPTH if max_depth is None else max_depth
    max_seconds = EXTRA_SCAN_MAX_SECONDS if max_seconds is None else max_seconds
    deadline = time.monotonic() + max(0.05, float(max_seconds))
    total = 0
    files = 0
    truncated = False
    stack = [(path, 0)]
    stop = False
    while stack and not stop:
        if time.monotonic() > deadline or files >= max_files:
            truncated = True
            break
        current, depth = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            continue
        with it:
            for entry in it:
                if files >= max_files or time.monotonic() > deadline:
                    truncated = True
                    stop = True
                    break
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if depth < max_depth:
                            stack.append((entry.path, depth + 1))
                        else:
                            truncated = True
                    elif entry.is_file(follow_symlinks=False):
                        files += 1
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    return total, files, truncated


def _extra_dir_item(path, size, files=0, truncated=False):
    name = os.path.basename(path.rstrip(os.sep)) or path
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    if truncated:
        what = ("用户指定纳入只读分析的目录「%s」，快速估算占用约 %s（达到遍历上限，没有继续深入所有子目录）。"
                % (name, large._human(size)))
        ev = ["约 %s · 快速估算（%d 个文件，已到遍历上限）" % (large._human(size), files), path]
    else:
        what = "用户指定纳入只读分析的目录「%s」，当前占用 %s。" % (name, large._human(size))
        ev = ["%s · 目录汇总" % large._human(size), path]
    return {
        "id": path,
        "name": name,
        "path": path,
        "location": "custom",
        "locationTitle": "自定义扫描目录",
        "locationShort": "自选目录",
        "sizeBytes": size,
        "mtime": mtime,
        "risk": "caution",
        "kind": "自定义扫描目录",
        "whatItIs": what,
        "whyLeft": "由用户在设置里手动加入扫描范围；本软件只读取目录结构和名称线索，不会自动修改或删除。",
        "confidence": "low",
        "relatedApp": "",
        "evidence": ev,
        "sizeTruncated": bool(truncated),
        "fileCountEstimate": files,
    }


def scan_extra_dirs(dirs, progress=None, skipped=None):
    """只读分析用户指定的绝对路径目录；有文件数/深度/时间上限，跳过系统临时目录。"""
    out = []
    seen = set()
    total = len([d for d in (dirs or []) if isinstance(d, str) and d.strip()])
    done = 0
    deadline = time.monotonic() + EXTRA_SCAN_TOTAL_SECONDS
    for raw in dirs or []:
        done += 1
        if not isinstance(raw, str):
            continue
        path = os.path.expanduser(raw.strip())
        if not path or not os.path.isabs(path):
            if skipped is not None:
                skipped.append((raw, "不是绝对路径"))
            continue
        path = os.path.normpath(path)
        if path in seen:
            continue
        seen.add(path)
        if os.path.islink(path) or not os.path.isdir(path):
            if skipped is not None:
                skipped.append((path, "不存在、是符号链接或不是目录"))
            continue
        reason = _extra_skip_reason(path)
        if reason:
            if skipped is not None:
                skipped.append((path, reason))
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            if skipped is not None:
                skipped.append((path, "达到自定义目录总耗时上限"))
            continue
        if progress is not None:
            try:
                progress(done, total, path)
            except Exception:  # noqa: BLE001
                pass
        try:
            size, files, truncated = _fast_dir_stats(path, max_seconds=min(EXTRA_SCAN_MAX_SECONDS, remaining))
        except Exception:  # noqa: BLE001
            size, files, truncated = 0, 0, True
        out.append(_extra_dir_item(path, size, files=files, truncated=truncated))
    return out

def _apply_knowledge_attribution(item, matches):
    """知识包命中且本地没有更强归属时，把知识包结论写进 attributionHint 供详情卡片直接展示。"""
    if not matches:
        return
    top = matches[0] if isinstance(matches[0], dict) else {}
    owner = str(top.get("owner") or "").strip()
    if not owner or owner == "无法确定":
        return
    kconf = str(top.get("confidence") or "medium").lower()
    if kconf not in ("high", "medium", "low"):
        kconf = "medium"
    cur = item.get("attributionHint") if isinstance(item.get("attributionHint"), dict) else {}
    cur_src = str(cur.get("source") or "")
    cur_conf = str(cur.get("confidence") or "low").lower()
    replace = False
    if not cur:
        replace = True
    elif cur_src == "reverseDns" and kconf in ("high", "medium"):
        replace = True
    elif cur_src not in ("installedApp", "metadata", "config", "configPath") and kconf == "high" and cur_conf != "high":
        replace = True
    if not replace:
        return
    reasons = top.get("matchReasons") or []
    title = top.get("title") or top.get("id") or owner
    basis = "知识包命中：%s" % title
    if reasons:
        basis += "（%s）" % "、".join(str(x) for x in reasons[:3])
    item["attributionHint"] = {
        "owner": owner,
        "confidence": kconf,
        "basis": basis,
        "purpose": str(top.get("purpose") or top.get("whatItIs") or "").strip(),
        "whyLeft": str(top.get("whyLeft") or "").strip(),
        "deleteImpact": str(top.get("deleteImpact") or "").strip(),
        "source": "knowledge",
        "bundleId": "",
    }


def enrich_with_knowledge(items, kb):
    try:
        apps = local_evidence.installed_apps()
    except Exception:  # noqa: BLE001
        apps = []
    for item in items:
        try:
            local_evidence.enrich_item(item, apps=apps)
        except Exception:  # noqa: BLE001
            item.setdefault("localHints", [])
        try:
            matches = kb.lookup(
                item.get("name") or "",
                item.get("path") or "",
                item.get("kind") or "",
                item.get("whatItIs") or "",
            )
        except Exception:  # noqa: BLE001
            matches = []
        item["knowledgeMatches"] = matches
        try:
            _apply_knowledge_attribution(item, matches)
        except Exception:  # noqa: BLE001
            pass
        try:
            local_evidence.annotate_installation(item, apps=apps)
        except Exception:  # noqa: BLE001
            pass
        kind = item.get("kind") or ""
        what = item.get("whatItIs") or ""
        conf = item.get("confidence") or "low"
        generic = (
            "无法确认" in kind or "隐藏目录" in kind
            or "可能是" in what or len(what) < 40
        )
        item["needsDeep"] = bool(matches) or generic or conf == "low" or (
            conf == "medium" and not matches
        )
        # 用于界面快速判断：已有高置信度本地结论且知识包也命中时标为已解释
        item["explained"] = conf == "high" and bool(what)
    return items


def run_scan(manager, kb):
    """后台扫描入口。manager 需提供 update_state(**kwargs)。"""
    try:
        manager.update_state(running=True, status="正在扫描应用残留位置（Library）…",
                             progress=0.05, error=None, items=[])
        st = core.ScanState()
        core.run_scan(st)
        items = list(st.items or [])

        manager.update_state(status="正在深挖主目录隐藏目录（如 ~/.local）…", progress=0.75)
        try:
            hidden = scan_hidden_dirs()
        except Exception:  # noqa: BLE001
            hidden = []
        existing = {it.get("path") for it in items}
        for it in hidden:
            if it.get("path") not in existing:
                items.append(it)
                existing.add(it.get("path"))

        settings = getattr(manager, "settings", None) or {}
        if settings.get("includeLibraryCaches", True):
            manager.update_state(status="正在只读分析 Library/Caches 应用缓存…", progress=0.82)
            try:
                caches = scan_library_caches()
            except Exception:  # noqa: BLE001
                caches = []
            for it in caches:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        if settings.get("includeAppSupport", True):
            manager.update_state(status="正在只读分析 Library/Application Support 应用数据…", progress=0.85)
            try:
                app_support = scan_app_support()
            except Exception:  # noqa: BLE001
                app_support = []
            for it in app_support:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        if settings.get("includeContainers", True):
            manager.update_state(status="正在只读分析 Library/Containers 与 Group Containers 应用容器…", progress=0.87)
            for scanner in (scan_library_containers, scan_group_containers):
                try:
                    containers = scanner()
                except Exception:  # noqa: BLE001
                    containers = []
                for it in containers:
                    if it.get("path") not in existing:
                        items.append(it)
                        existing.add(it.get("path"))

        if settings.get("includeLibraryExtras", True):
            manager.update_state(status="正在只读分析 Library 其他残留（Logs / HTTPStorages / WebKit / Saved Application State）…", progress=0.885)
            try:
                extras = scan_library_extras()
            except Exception:  # noqa: BLE001
                extras = []
            for it in extras:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        if settings.get("includePreferences", True):
            manager.update_state(status="正在只读分析 Library/Preferences 偏好设置文件…", progress=0.895)
            try:
                prefs = scan_preferences()
            except Exception:  # noqa: BLE001
                prefs = []
            for it in prefs:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        extra_dirs = settings.get("extraScanDirs") or []
        extra_skipped = []
        if extra_dirs:
            manager.update_state(status="正在只读分析自定义目录…", progress=0.86)

            def _extra_progress(done, total, path):
                frac = float(done) / max(1, int(total))
                manager.update_state(
                    status="正在只读分析自定义目录（%d/%d）：%s…" % (
                        done, total, os.path.basename(path.rstrip(os.sep)) or path),
                    progress=min(0.91, 0.86 + 0.05 * frac),
                )

            try:
                extra = scan_extra_dirs(extra_dirs, progress=_extra_progress, skipped=extra_skipped)
            except Exception:  # noqa: BLE001
                extra = []
            for it in extra:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        manager.update_state(status="正在提取本地线索并匹配知识包…", progress=0.92)
        enrich_with_knowledge(items, kb)
        try:
            history_summary = history.annotate_and_record(items)
        except Exception:  # noqa: BLE001
            history_summary = None
        items.sort(key=lambda x: (not x.get("needsDeep"), -(x.get("sizeBytes") or 0)))

        total = sum((it.get("sizeBytes") or 0) for it in items)
        manager.update_state(
            items=items, progress=1.0, history=history_summary,
            status=("扫描完成：%d 项，其中 %d 项可深度分析"
                    % (len(items), sum(1 for x in items if x.get("needsDeep"))))
                   + ("，跳过 %d 个无效或系统目录" % len(extra_skipped) if extra_skipped else ""),
            totalBytes=total, finishedAt=time.time(), running=False,
        )
    except Exception as exc:  # noqa: BLE001
        manager.update_state(running=False, error=str(exc),
                             status="扫描出错：%s" % exc)