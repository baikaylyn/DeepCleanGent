"""扫描历史快照与前后对比。

每次扫描完成后保存当前条目路径、体积与归属的轻量快照（最多保留 10 次），
下一次扫描时给每个条目标注「新增 / 变大 / 变小 / 持平」，方便看出哪些目录在增长、
哪些是最近才出现的，以及哪些目录已经消失。
"""

from __future__ import annotations

import json
import os
import time

import store

HISTORY_PATH = os.path.join(store.SUPPORT, "history.json")
MAX_SNAPSHOTS = 10
MIN_CHANGE_BYTES = 1024 * 1024


def _load(path=None):
    path = path or HISTORY_PATH
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict):
        raw = raw.get("snapshots")
    if not isinstance(raw, list):
        return []
    out = []
    for snap in raw:
        if not isinstance(snap, dict):
            continue
        items = snap.get("items")
        if not isinstance(items, dict):
            items = {}
        clean_items = {}
        for k, v in items.items():
            if not isinstance(k, str) or not k:
                continue
            if not isinstance(v, dict):
                continue
            clean_items[k] = {
                "name": str(v.get("name") or ""),
                "sizeBytes": int(v.get("sizeBytes") or 0),
                "location": str(v.get("location") or ""),
                "owner": str(v.get("owner") or ""),
            }
        try:
            at = float(snap.get("at") or 0)
        except (TypeError, ValueError):
            at = 0.0
        out.append({
            "at": at,
            "count": len(clean_items),
            "totalBytes": sum(x["sizeBytes"] for x in clean_items.values()),
            "items": clean_items,
        })
    out.sort(key=lambda x: x.get("at") or 0)
    return out[-MAX_SNAPSHOTS:]


def _snapshot(items, at=None):
    ts = time.time() if at is None else float(at)
    table = {}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        path = str(it.get("path") or "").strip()
        if not path:
            continue
        try:
            size = int(it.get("sizeBytes") or 0)
        except (TypeError, ValueError):
            size = 0
        attr = it.get("attributionHint") if isinstance(it.get("attributionHint"), dict) else {}
        table[path] = {
            "name": str(it.get("name") or os.path.basename(path.rstrip(os.sep)) or path),
            "sizeBytes": size,
            "location": str(it.get("location") or ""),
            "owner": str(attr.get("owner") or ""),
        }
    return {
        "at": ts,
        "count": len(table),
        "totalBytes": sum(x["sizeBytes"] for x in table.values()),
        "items": table,
    }


def _save(snapshots, path=None):
    path = path or HISTORY_PATH
    directory = os.path.dirname(path) or store.SUPPORT
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "snapshots": snapshots[-MAX_SNAPSHOTS:]},
                  fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def annotate_and_record(items, at=None, path=None):
    """对比上次快照并给当前条目写入 historyChange，然后保存本次快照。

    返回本次对比摘要（给界面状态栏展示）。任何读写失败都不影响扫描本身。
    """
    ts = time.time() if at is None else float(at)
    items = [it for it in (items or []) if isinstance(it, dict)]
    try:
        snapshots = _load(path)
    except Exception:  # noqa: BLE001
        snapshots = []
    previous = snapshots[-1] if snapshots else None
    prev_items = previous.get("items") if isinstance(previous, dict) else {}
    prev_at = previous.get("at") if isinstance(previous, dict) else None
    prev_total = sum(int(v.get("sizeBytes") or 0) for v in prev_items.values()) if previous else 0

    new_count = grown_count = shrank_count = same_count = changed_count = 0
    current_paths = set()
    total = 0
    for it in items:
        p = str(it.get("path") or "").strip()
        try:
            size = int(it.get("sizeBytes") or 0)
        except (TypeError, ValueError):
            size = 0
        total += size
        if not p:
            it["historyChange"] = {"state": "same", "deltaBytes": 0, "previousSizeBytes": size}
            same_count += 1
            continue
        current_paths.add(p)
        if previous is None:
            it["historyChange"] = {
                "state": "baseline", "deltaBytes": 0,
                "previousSizeBytes": size,
            }
            same_count += 1
            continue
        old = prev_items.get(p)
        if old is None:
            it["historyChange"] = {
                "state": "new", "deltaBytes": size,
                "previousSizeBytes": 0,
            }
            new_count += 1
            changed_count += 1
            continue
        prev_size = int(old.get("sizeBytes") or 0)
        delta = size - prev_size
        if abs(delta) < MIN_CHANGE_BYTES:
            state = "same"
            delta = 0
            same_count += 1
        elif delta > 0:
            state = "grown"
            grown_count += 1
            changed_count += 1
        else:
            state = "shrank"
            shrank_count += 1
            changed_count += 1
        it["historyChange"] = {
            "state": state, "deltaBytes": delta,
            "previousSizeBytes": prev_size,
        }

    removed = []
    if previous is not None:
        for p, old in prev_items.items():
            if p in current_paths:
                continue
            removed.append({
                "path": p,
                "name": str(old.get("name") or os.path.basename(p.rstrip(os.sep)) or p),
                "sizeBytes": int(old.get("sizeBytes") or 0),
                "owner": str(old.get("owner") or ""),
            })
        removed.sort(key=lambda x: -x["sizeBytes"])

    summary = {
        "at": ts,
        "previousAt": prev_at,
        "firstScan": previous is None,
        "count": len(items),
        "previousCount": len(prev_items) if previous is not None else 0,
        "totalBytes": total,
        "previousTotalBytes": prev_total if previous is not None else 0,
        "deltaBytes": (total - prev_total) if previous is not None else 0,
        "newCount": new_count,
        "grownCount": grown_count,
        "shrankCount": shrank_count,
        "sameCount": same_count,
        "changedCount": changed_count,
        "removedCount": len(removed),
        "removedBytes": sum(x["sizeBytes"] for x in removed),
        "removed": removed[:20],
    }
    if items:
        try:
            snapshots = snapshots + [_snapshot(items, ts)]
            _save(snapshots, path)
        except Exception:  # noqa: BLE001
            summary["saveError"] = "扫描历史写入失败（不影响本次对比）"
    return summary


def load_summary(path=None):
    """读取最近一次快照的元信息（供只读查询/测试使用）。"""
    snaps = _load(path)
    if not snaps:
        return None
    last = snaps[-1]
    return {
        "at": last.get("at"),
        "count": last.get("count"),
        "totalBytes": last.get("totalBytes"),
        "snapshots": len(snaps),
    }