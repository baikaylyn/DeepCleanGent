"""本地模型分析结果缓存：相同条目/知识命中/模型不重复请求模型。"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time

import store

CACHE_PATH = "".join([store.SUPPORT, "/analysis-cache.json"])
MAX_ENTRIES = 500
_LOCK = threading.RLock()


def _read():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(doc):
    try:
        import os
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, CACHE_PATH)
        return True
    except OSError:
        return False


def key_for(item, matches, model_key):
    """根据条目关键信息、知识命中和模型身份生成缓存键。"""
    match_key = []
    for m in matches or []:
        if isinstance(m, dict):
            match_key.append([
                str(m.get("id") or ""),
                str(m.get("title") or ""),
                str(m.get("confidence") or ""),
            ])
    payload = {
        "path": str(item.get("path") or ""),
        "name": str(item.get("name") or ""),
        "sizeBytes": item.get("sizeBytes") or 0,
        "mtime": item.get("mtime") or 0,
        "kind": str(item.get("kind") or ""),
        "whatItIs": str(item.get("whatItIs") or ""),
        "localHints": [str(h) for h in (item.get("localHints") or [])],
        "attribution": item.get("attributionHint") or {},
        "matches": match_key,
        "model": str(model_key or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get(path, key):
    path = str(path or "")
    if not path or not key:
        return None
    with _LOCK:
        doc = _read()
        entries = doc.get("entries") if isinstance(doc.get("entries"), dict) else {}
        entry = entries.get(path)
        if not isinstance(entry, dict):
            return None
        if entry.get("key") != key:
            return None
        model = entry.get("model")
        if not isinstance(model, dict):
            return None
        return {
            "model": copy.deepcopy(model),
            "savedAt": str(entry.get("savedAt") or ""),
        }


def put(path, key, model):
    path = str(path or "")
    if not path or not key or not isinstance(model, dict):
        return False
    with _LOCK:
        doc = _read()
        entries = doc.get("entries") if isinstance(doc.get("entries"), dict) else {}
        entries.pop(path, None)
        entries[path] = {
            "key": key,
            "savedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "model": copy.deepcopy(model),
        }
        while len(entries) > MAX_ENTRIES:
            oldest = next(iter(entries))
            entries.pop(oldest, None)
        doc = {
            "version": 1,
            "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "entries": entries,
        }
        return _write(doc)


def count():
    with _LOCK:
        doc = _read()
        entries = doc.get("entries") if isinstance(doc.get("entries"), dict) else {}
        return len(entries)


def clear():
    with _LOCK:
        _write({"version": 1, "updatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "entries": {}})