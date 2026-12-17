"""对单个条目做深度分析：本地证据 + 知识包 + 可选本地小模型。"""

from __future__ import annotations

import json
import os
import sys

import analysis_cache
import candidates as candidates_mod
import knowledge as knowledge_mod
import model as model_mod
import store


def select_batch_items(items, scope="unmatched"):
    """按范围挑选批量模型分析的条目。

    unmatched：知识库未命中的条目；
    uncertain：可能残留（本机未找到已安装应用）或尚未确认归属的条目。
    """
    scope = str(scope or "unmatched")
    if scope == "uncertain":
        picked = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            attr = it.get("attributionHint") if isinstance(it.get("attributionHint"), dict) else {}
            state = (attr.get("installStatus") or {}).get("state") if isinstance(attr.get("installStatus"), dict) else ""
            if state == "not_found" or not attr.get("owner"):
                picked.append(it)
        return picked
    return [it for it in (items or []) if isinstance(it, dict) and not (it.get("knowledgeMatches") or [])]


def _matches_for(item, kb):
    return item.get("knowledgeMatches") or kb.lookup(
        item.get("name") or "",
        item.get("path") or "",
        item.get("kind") or "",
        item.get("whatItIs") or "",
    )


def _model_key(resolved):
    return "%s|%s|%s" % (
        resolved.get("mode") or "",
        resolved.get("model") or "",
        resolved.get("label") or "",
    )


def _base_result(item, matches, resolved):
    return {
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


def peek_cached(item, kb=None, settings=None):
    """只读取已有缓存，不调用模型；用于界面重新选中条目时即时展示。"""
    settings = settings or store.load_settings()
    kb = kb or knowledge_mod.KnowledgeBase()
    try:
        matches = _matches_for(item, kb)
        resolved = model_mod.resolve_model(settings)
        key = analysis_cache.key_for(item, matches, _model_key(resolved))
        cached = analysis_cache.get(item.get("path") or "", key)
        if not cached:
            return None
        result = _base_result(item, matches, resolved)
        result["model"] = cached["model"]
        result["modelUsed"] = True
        result["cached"] = True
        result["cachedAt"] = cached.get("savedAt") or ""
        return result
    except Exception:  # noqa: BLE001
        return None


def analyze(item, kb=None, settings=None, force=False):
    settings = settings or store.load_settings()
    kb = kb or knowledge_mod.KnowledgeBase()
    matches = _matches_for(item, kb)
    resolved = model_mod.resolve_model(settings)
    result = _base_result(item, matches, resolved)
    if not settings.get("modelEnabled"):
        result["modelError"] = "本地模型未启用：可在右上角「设置」中开启。"
        return result
    cache_key = analysis_cache.key_for(item, matches, _model_key(resolved))
    if not force:
        cached = analysis_cache.get(item.get("path") or "", cache_key)
        if cached:
            result["model"] = cached["model"]
            result["modelUsed"] = True
            result["cached"] = True
            result["cachedAt"] = cached.get("savedAt") or ""
            return result
    try:
        result["model"] = model_mod.analyze_item(item, matches, settings)
        result["modelUsed"] = True
        analysis_cache.put(item.get("path") or "", cache_key, result["model"])
        if not matches:
            try:
                candidates_mod.record_candidate(item, result["model"])
                result["candidateSaved"] = True
            except Exception:  # noqa: BLE001
                result["candidateSaved"] = False
    except Exception as exc:  # noqa: BLE001
        result["modelError"] = str(exc)
    return result


def ask(item, question, history=None, kb=None, settings=None, analysis=None):
    """在单个目录已有证据和模型分析基础上，回答用户追问。"""
    settings = settings or store.load_settings()
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "请输入想追问的问题"}
    if len(question) > 500:
        return {"ok": False, "error": "问题太长，请控制在 500 字以内"}
    if not settings.get("modelEnabled"):
        return {"ok": False, "error": "本地模型未启用：可在右上角「设置」中开启。"}
    kb = kb or knowledge_mod.KnowledgeBase()
    matches = _matches_for(item, kb)
    try:
        answer = model_mod.answer_question(item, matches, question, history, settings, analysis)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "path": item.get("path") or ""}
    resolved = model_mod.resolve_model(settings)
    return {
        "ok": True,
        "path": item.get("path") or "",
        "question": question,
        "answer": answer,
        "modelName": resolved.get("model") or "",
    }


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