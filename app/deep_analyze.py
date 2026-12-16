"""对单个条目做深度分析：本地证据 + 知识包 + 可选本地小模型。"""

from __future__ import annotations

import json
import os
import sys

import candidates as candidates_mod
import knowledge as knowledge_mod
import model as model_mod
import store


def analyze(item, kb=None, settings=None):
    settings = settings or store.load_settings()
    kb = kb or knowledge_mod.KnowledgeBase()
    matches = item.get("knowledgeMatches") or kb.lookup(
        item.get("name") or "",
        item.get("path") or "",
        item.get("kind") or "",
        item.get("whatItIs") or "",
    )
    resolved = model_mod.resolve_model(settings)
    result = {
        "ok": True,
        "path": item.get("path") or "",
        "name": item.get("name") or "",
        "matches": matches,
        "model": None,
        "modelError": None,
        "modelUsed": False,
        "modelName": resolved.get("model") or "",
        "modelEndpoint": resolved.get("endpoint") or "",
    }
    if not settings.get("modelEnabled"):
        result["modelError"] = "本地模型未启用：可在右上角「设置」中开启。"
        return result
    try:
        result["model"] = model_mod.analyze_item(item, matches, settings)
        result["modelUsed"] = True
        if not matches:
            try:
                candidates_mod.record_candidate(item, result["model"])
                result["candidateSaved"] = True
            except Exception:  # noqa: BLE001
                result["candidateSaved"] = False
    except Exception as exc:  # noqa: BLE001
        result["modelError"] = str(exc)
    return result


def main():
    if len(sys.argv) < 2:
        print("usage: deep_analyze.py <request.json>", file=sys.stderr)
        return 2
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        req = json.load(fh)
    item = req.get("item") if isinstance(req, dict) else None
    if not isinstance(item, dict):
        print(json.dumps({"ok": False, "error": "请求里没有 item"}, ensure_ascii=False))
        return 2
    settings = req.get("settings") if isinstance(req.get("settings"), dict) else None
    print(json.dumps(analyze(item, None, settings), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())