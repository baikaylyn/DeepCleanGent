"""模型解释过的未命中目录 → 知识包候选草稿。

日常扫描中，如果某个目录没有被知识库命中、但内置模型给出了解释，
就自动收集成一条候选知识；用户在设置里导出 JSON，审核后合并进
DeepCleanGent-Knowledge 仓库再发版。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

import store

CANDIDATES_PATH = os.path.join(store.SUPPORT, "candidates.json")
MAX_CANDIDATES = 500


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return s or "unknown"


def _entry_from_item(item, model_result):
    name = str(item.get("name") or os.path.basename(str(item.get("path") or "")) or "").strip()
    path = str(item.get("path") or "")
    model = model_result if isinstance(model_result, dict) else {}
    owner = str(model.get("owner") or item.get("relatedApp") or name).strip()
    confidence = str(model.get("confidence") or "medium").lower()
    if confidence not in ("high", "medium", "low"):
        confidence = "medium"
    dir_names = []
    if name:
        dir_names.append(name)
    path_contains = []
    low = path.replace(os.sep, "/").lower()
    if "/library/application support/" in low:
        tail = path.replace(os.sep, "/").split("/Library/Application Support/", 1)[-1].strip("/")
        if tail:
            path_contains.append(tail.lower())
    keywords = []
    if owner and owner != "无法确定":
        keywords.append(owner)
    evidence = []
    if isinstance(model.get("basis"), list):
        evidence = [str(x) for x in model["basis"][:5]]
    return {
        "id": "candidate-" + _slug(name),
        "title": "%s（%s）" % (name or "未命名目录", owner) if owner else (name or "未命名目录"),
        "dirNames": dir_names,
        "bundleIds": [],
        "pathContains": path_contains,
        "keywords": keywords,
        "owner": owner or "无法确定",
        "purpose": str(model.get("purpose") or item.get("whatItIs") or "").strip(),
        "whyLeft": str(model.get("whyLeft") or item.get("whyLeft") or "").strip(),
        "deleteImpact": str(model.get("deleteImpact") or "").strip(),
        "confidence": confidence,
        "source": "model-candidate",
        "updatedAt": time.strftime("%Y-%m-%d"),
        "evidence": evidence,
        "needsMoreEvidence": bool(model.get("needsMoreEvidence")),
        "candidatePath": path,
    }


def _path_hash(path):
    return hashlib.sha1(str(path or "").encode("utf-8")).hexdigest()[:6]


def _norm_path(path):
    try:
        return os.path.normpath(str(path or ""))
    except Exception:  # noqa: BLE001
        return str(path or "")


def record_candidate(item, model_result):
    """记录/更新一条候选；同一路径更新原条目，不同路径同名目录自动加路径哈希避免 id 冲突。"""
    path = CANDIDATES_PATH
    doc = _read(path)
    entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
    entry = _entry_from_item(item, model_result)
    entry_path = _norm_path(entry.get("candidatePath"))
    replaced = False
    for i, old in enumerate(entries):
        if not isinstance(old, dict):
            continue
        old_path = _norm_path(old.get("candidatePath"))
        if entry_path and old_path and old_path == entry_path:
            # 同一路径重复分析：保留原 id，避免已经人工关联的 id 漂移
            old_id = str(old.get("id") or "")
            if old_id:
                entry["id"] = old_id
            entries[i] = entry
            replaced = True
            break
    if not replaced:
        used = {str(old.get("id") or "") for old in entries if isinstance(old, dict)}
        base_id = entry.get("id") or ("candidate-" + _slug(entry.get("name") or entry.get("title")))
        entry["id"] = base_id
        if base_id in used:
            suffix = _path_hash(entry_path or entry.get("title"))
            candidate_id = "%s-%s" % (base_id, suffix)
            n = 2
            while candidate_id in used:
                candidate_id = "%s-%s-%d" % (base_id, suffix, n)
                n += 1
            entry["id"] = candidate_id
        entries.append(entry)
    if len(entries) > MAX_CANDIDATES:
        entries = entries[-MAX_CANDIDATES:]
    doc = {
        "version": 1,
        "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "entries": entries,
    }
    try:
        _write(path, doc)
    except OSError:
        pass
    return entry


def list_candidates():
    doc = _read(CANDIDATES_PATH)
    entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
    return [e for e in entries if isinstance(e, dict)]


def count_candidates():
    return len(list_candidates())


def export_pack(dest_dir=None):
    entries = list_candidates()
    if not entries:
        raise RuntimeError("还没有候选知识：先对知识库未命中的目录点击「用本地模型分析」。")
    dest_dir = dest_dir or os.path.expanduser("~/Downloads")
    if not os.path.isdir(dest_dir):
        dest_dir = store.ensure_support()
    os.makedirs(dest_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(dest_dir, "DeepCleanGent-knowledge-candidates-%s.json" % stamp)
    pack = {
        "version": "candidates-" + time.strftime("%Y.%m.%d"),
        "updatedAt": time.strftime("%Y-%m-%d"),
        "note": "DeepCleanGent 候选知识包：请人工审核后合并进 DeepCleanGent-Knowledge/knowledge.json 再发布 Release。",
        "entries": entries,
    }
    _write(path, pack)
    return {"path": path, "count": len(entries), "version": pack["version"]}

EDITABLE_FIELDS = ("title", "owner", "purpose", "whyLeft", "deleteImpact", "confidence")


def _save_entries(entries, path=None):
    path = path or CANDIDATES_PATH
    doc = {
        "version": 1,
        "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "entries": entries,
    }
    _write(path, doc)
    return doc


def _find_entry(cid):
    doc = _read(CANDIDATES_PATH)
    entries = doc.get("entries") if isinstance(doc.get("entries"), list) else []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        if (entry.get("id") or entry.get("title")) == cid:
            return entries, idx, entry
    return entries, -1, None


def update_candidate(cid, patch):
    """修改一条候选知识并保存；返回更新后的条目。"""
    if not isinstance(patch, dict):
        patch = {}
    entries, idx, entry = _find_entry(str(cid or ""))
    if entry is None:
        raise RuntimeError("候选知识不存在：%s" % cid)
    updated = dict(entry)
    for key in EDITABLE_FIELDS:
        if key in patch and patch[key] is not None:
            updated[key] = str(patch[key]).strip()
    if updated.get("confidence") not in ("high", "medium", "low"):
        updated["confidence"] = "medium"
    if not updated.get("title"):
        updated["title"] = updated.get("owner") or "未命名目录"
    if not updated.get("owner"):
        updated["owner"] = "无法确定"
    updated["updatedAt"] = time.strftime("%Y-%m-%d")
    entries[idx] = updated
    try:
        _save_entries(entries)
    except OSError:
        pass
    return updated


def delete_candidate(cid):
    """删除一条候选知识；返回删除后的剩余数量。"""
    entries, idx, entry = _find_entry(str(cid or ""))
    if entry is None:
        raise RuntimeError("候选知识不存在：%s" % cid)
    entries.pop(idx)
    try:
        _save_entries(entries)
    except OSError:
        pass
    return len(entries)


def merge_candidate(cid, kb=None, patch=None):
    """把候选（可同时应用编辑）合并进本机知识库并移出候选列表。"""
    if isinstance(patch, dict) and any(k in patch for k in EDITABLE_FIELDS):
        update_candidate(cid, patch)
    entries, idx, entry = _find_entry(str(cid or ""))
    if entry is None:
        raise RuntimeError("候选知识不存在：%s" % cid)
    import knowledge as knowledge_mod
    kb = kb or knowledge_mod.KnowledgeBase()
    kentry = {
        "id": entry.get("id") or ("candidate-" + _slug(entry.get("title"))),
        "title": entry.get("title") or entry.get("owner") or "未命名条目",
        "owner": entry.get("owner") or "无法确定",
        "purpose": entry.get("purpose") or "",
        "whyLeft": entry.get("whyLeft") or "",
        "deleteImpact": entry.get("deleteImpact") or "",
        "confidence": entry.get("confidence") if entry.get("confidence") in ("high", "medium", "low") else "medium",
        "dirNames": entry.get("dirNames") or [],
        "bundleIds": entry.get("bundleIds") or [],
        "pathContains": entry.get("pathContains") or [],
        "keywords": entry.get("keywords") or [],
        "source": "local-candidate",
        "updatedAt": time.strftime("%Y-%m-%d"),
    }
    merged = kb.add_local_entry(kentry)
    entries.pop(idx)
    try:
        _save_entries(entries)
    except OSError:
        pass
    return {"entry": merged, "count": len(entries)}
