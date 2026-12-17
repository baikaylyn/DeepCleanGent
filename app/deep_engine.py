"""DeepCleanGent 扫描编排：复用 ClearGent 内核 + 隐藏目录深挖 + 知识库匹配。"""

from __future__ import annotations

import os
import time

import core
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


def _extra_dir_item(path, size):
    name = os.path.basename(path.rstrip(os.sep)) or path
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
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
        "whatItIs": "用户指定纳入只读分析的目录「%s」，当前占用 %s。" % (name, large._human(size)),
        "whyLeft": "由用户在设置里手动加入扫描范围；本软件只读取目录结构和名称线索，不会自动修改或删除。",
        "confidence": "low",
        "relatedApp": "",
        "evidence": ["%s · 目录汇总" % large._human(size), path],
    }


def scan_extra_dirs(dirs):
    """只读分析用户指定的绝对路径目录（跳过不存在、符号链接或非目录项）。"""
    out = []
    seen = set()
    for raw in dirs or []:
        if not isinstance(raw, str):
            continue
        path = os.path.expanduser(raw.strip())
        if not path or not os.path.isabs(path):
            continue
        path = os.path.normpath(path)
        if path in seen or os.path.islink(path) or not os.path.isdir(path):
            continue
        seen.add(path)
        try:
            size = core.directory_size(path)
        except Exception:  # noqa: BLE001
            size = 0
        out.append(_extra_dir_item(path, size))
    return out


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

        extra_dirs = settings.get("extraScanDirs") or []
        if extra_dirs:
            manager.update_state(status="正在只读分析自定义目录…", progress=0.86)
            try:
                extra = scan_extra_dirs(extra_dirs)
            except Exception:  # noqa: BLE001
                extra = []
            for it in extra:
                if it.get("path") not in existing:
                    items.append(it)
                    existing.add(it.get("path"))

        manager.update_state(status="正在提取本地线索并匹配知识包…", progress=0.92)
        enrich_with_knowledge(items, kb)
        items.sort(key=lambda x: (not x.get("needsDeep"), -(x.get("sizeBytes") or 0)))

        total = sum((it.get("sizeBytes") or 0) for it in items)
        manager.update_state(
            items=items, progress=1.0,
            status="扫描完成：%d 项，其中 %d 项可深度分析"
                   % (len(items), sum(1 for x in items if x.get("needsDeep"))),
            totalBytes=total, finishedAt=time.time(), running=False,
        )
    except Exception as exc:  # noqa: BLE001
        manager.update_state(running=False, error=str(exc),
                             status="扫描出错：%s" % exc)