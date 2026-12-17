#!/usr/bin/env python3
"""DeepCleanGent 本地服务：给 App 内 WKWebView 提供静态页面和 /api/*。"""

from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import store  # noqa: E402
import knowledge as knowledge_mod  # noqa: E402
import deep_engine  # noqa: E402
import deep_analyze  # noqa: E402
import runtime  # noqa: E402
import candidates  # noqa: E402
import report as report_mod  # noqa: E402
import updater  # noqa: E402

WEB_DIR = os.path.join(HERE, "web")


class AppState:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = store.load_settings()
        self.kb = knowledge_mod.KnowledgeBase()
        self.state = {
            "running": False,
            "status": "准备就绪",
            "progress": 0.0,
            "items": [],
            "count": 0,
            "totalBytes": 0,
            "finishedAt": None,
            "error": None,
            "history": None,
        }
        self.scan_thread = None
        self.knowledge_notice = ""
        self.analysis_results = {}
        self.batch_items = []
        self.batch_thread = None
        self.batch = {
            "running": False, "total": 0, "done": 0,
            "succeeded": 0, "cached": 0, "failed": 0,
            "current": "", "canceled": False, "scope": "",
            "startedAt": None, "finishedAt": None,
        }

    def update_state(self, **kwargs):
        with self.lock:
            for k, v in kwargs.items():
                self.state[k] = v
            self.state["count"] = len(self.state.get("items") or [])

    def snapshot(self):
        with self.lock:
            out = copy.deepcopy(self.state)
        out["knowledge"] = dict(self.kb.meta)
        out["knowledgeNotice"] = self.knowledge_notice
        out["appVersion"] = updater.current_version()
        settings = self.settings
        mode = settings.get("modelMode") or "builtin"
        out["modelMode"] = mode
        out["modelEnabled"] = bool(settings.get("modelEnabled"))
        out["manifestUrl"] = settings.get("manifestUrl") or ""
        out["modelConfigured"] = bool(settings.get("modelEndpoint") and settings.get("modelName"))
        out["modelName"] = settings.get("modelName") or ""
        if mode == "builtin":
            rt = runtime.status()
            out["modelRuntime"] = rt
            out["modelName"] = runtime.model_label()
            out["modelConfigured"] = bool(rt.get("state") == "running")
            out["modelDisplay"] = runtime.model_label()
            out["builtinModel"] = runtime.current_model_key()
        else:
            out["modelRuntime"] = None
            out["modelDisplay"] = settings.get("modelName") or "未配置"
            out["builtinModel"] = runtime.current_model_key()
        try:
            out["candidateCount"] = candidates.count_candidates()
        except Exception:  # noqa: BLE001
            out["candidateCount"] = 0
        out["batch"] = self.batch_snapshot()
        return out

    def public_settings(self):
        s = dict(self.settings)
        s["hasApiKey"] = bool(s.get("modelApiKey"))
        s["modelApiKey"] = ""
        return s

    def start_scan(self):
        with self.lock:
            if self.scan_thread and self.scan_thread.is_alive():
                return False
            self.update_state(running=True, status="准备扫描…", progress=0.01, error=None)
            self.scan_thread = threading.Thread(
                target=deep_engine.run_scan, args=(self, self.kb), daemon=True
            )
            self.scan_thread.start()
            return True

    def start_auto_knowledge_sync(self):
        """应用启动后后台检查知识包更新，不阻塞界面。"""
        def _worker():
            time.sleep(1.2)
            try:
                settings = store.load_settings()
                if not settings.get("autoSyncKnowledge", True):
                    return
                url = (settings.get("manifestUrl") or "").strip()
                if not url:
                    return
                old_meta = dict(self.kb.meta or {})
                meta = self.kb.sync(url)
                old_v = old_meta.get("version")
                new_v = meta.get("version")
                updated = old_v != new_v
                self.knowledge_notice = (
                    "启动检查：知识包已更新 %s → %s（%s 条，%s）" % (old_v or "未同步", new_v, meta.get("entryCount"), meta.get("syncedAt") or "")
                    if updated else
                    "启动检查：知识包已是最新 %s（%s 条，%s）" % (new_v, meta.get("entryCount"), meta.get("syncedAt") or "")
                )
                # 如果之前已扫描过，按新知识库刷新匹配结果
                if updated:
                    with self.lock:
                        items = copy.deepcopy(self.state.get("items") or [])
                    if items:
                        deep_engine.enrich_with_knowledge(items, self.kb)
                        items.sort(key=lambda x: (not x.get("needsDeep"), -(x.get("sizeBytes") or 0)))
                        self.update_state(items=items)
            except Exception as exc:  # noqa: BLE001
                self.knowledge_notice = "启动检查知识包失败：%s（可在设置里手动同步）" % exc
        threading.Thread(target=_worker, daemon=True).start()

    def find_item(self, path):
        with self.lock:
            for it in self.state.get("items") or []:
                if it.get("path") == path:
                    return copy.deepcopy(it)
        return None

    def remember_analysis(self, path, result):
        if not path:
            return
        with self.lock:
            self.analysis_results[path] = copy.deepcopy(result)

    def get_analysis(self, item):
        path = item.get("path") or ""
        with self.lock:
            cached = self.analysis_results.get(path)
        if cached is not None:
            return cached
        return deep_analyze.peek_cached(item, self.kb, self.settings)

    def batch_snapshot(self):
        with self.lock:
            return copy.deepcopy(self.batch)

    def start_batch(self, force=False, scope="unmatched"):
        scope = "uncertain" if str(scope or "") == "uncertain" else "unmatched"
        with self.lock:
            if self.batch.get("running"):
                return {"ok": True, "started": False, "message": "批量分析正在进行中",
                        "batch": self.batch_snapshot()}
            with self.lock:
                selected = [
                    copy.deepcopy(it)
                    for it in deep_analyze.select_batch_items(self.state.get("items") or [], scope)
                ]
            if not selected:
                return {"ok": False, "error": ("当前没有可能残留或尚未确认归属的条目" if scope == "uncertain"
                                               else "当前没有知识库未命中的条目")}
            self.batch_items = selected
            self.batch = {
                "running": True, "total": len(selected), "done": 0,
                "succeeded": 0, "cached": 0, "failed": 0,
                "current": "", "canceled": False, "scope": scope,
                "startedAt": time.time(), "finishedAt": None,
            }
            self.batch_thread = threading.Thread(
                target=self._run_batch, args=(bool(force),), daemon=True
            )
            self.batch_thread.start()
            return {"ok": True, "started": True, "total": len(selected), "scope": scope,
                    "batch": self.batch_snapshot()}

    def cancel_batch(self):
        with self.lock:
            if self.batch.get("running"):
                self.batch["canceled"] = True
            return {"ok": True, "batch": self.batch_snapshot()}

    def _run_batch(self, force=False):
        items = list(self.batch_items)
        for item in items:
            with self.lock:
                if self.batch.get("canceled"):
                    break
                self.batch["current"] = item.get("name") or item.get("path") or ""
            path = item.get("path") or ""
            try:
                res = deep_analyze.analyze(item, self.kb, self.settings, force=force)
            except Exception as exc:  # noqa: BLE001
                res = {
                    "ok": False, "path": path, "name": item.get("name") or "",
                    "matches": item.get("knowledgeMatches") or [], "model": None,
                    "modelError": str(exc), "modelUsed": False,
                }
            self.remember_analysis(path, res)
            with self.lock:
                self.batch["done"] += 1
                if res.get("modelUsed"):
                    if res.get("cached"):
                        self.batch["cached"] += 1
                    else:
                        self.batch["succeeded"] += 1
                else:
                    self.batch["failed"] += 1
                self.batch["current"] = ""
        with self.lock:
            self.batch["running"] = False
            self.batch["current"] = ""
            self.batch["finishedAt"] = time.time()


APP = None


class Handler(BaseHTTPRequestHandler):
    server_version = "DeepCleanGent/0.6"

    def log_message(self, fmt, *args):
        # 静默常规访问日志，避免终端刷屏
        pass

    # ------------------------------------------------------------ helpers
    def _send_bytes(self, data, content_type="application/octet-stream", code=200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, "application/json; charset=utf-8", code)

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > 2 * 1024 * 1024:
            raise ValueError("请求太大")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ValueError("请求不是合法 JSON")
        return data if isinstance(data, dict) else {}

    def _serve_static(self, path):
        rel = path.split("?", 1)[0]
        if rel in ("", "/"):
            rel = "/index.html"
        if ".." in rel or "\\" in rel:
            self._send_json({"ok": False, "error": "forbidden"}, 403)
            return
        file_path = os.path.join(WEB_DIR, rel.lstrip("/"))
        if not os.path.isfile(file_path):
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        try:
            with open(file_path, "rb") as fh:
                data = fh.read()
        except OSError:
            self._send_json({"ok": False, "error": "read failed"}, 500)
            return
        ctype = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send_bytes(data, ctype)

    # ------------------------------------------------------------ routes
    def do_GET(self):
        if self.path.startswith("/api/state"):
            self._send_json(APP.snapshot())
            return
        if self.path.startswith("/api/settings"):
            self._send_json({"ok": True, "settings": APP.public_settings()})
            return
        if self.path.startswith("/api/ping"):
            self._send_json({"ok": True, "app": "DeepCleanGent"})
            return
        if self.path.startswith("/api/update/check"):
            query = parse_qs(urlparse(self.path).query)
            force = (query.get("force") or ["0"])[0] in ("1", "true", "yes")
            self._send_json(updater.check(force=force))
            return
        if self.path.startswith("/api/model/status"):
            self._send_json({"ok": True, "runtime": runtime.status()})
            return
        if self.path.startswith("/api/knowledge/candidates"):
            entries = candidates.list_candidates()
            self._send_json({"ok": True, "count": len(entries), "candidates": entries})
            return
        if self.path.startswith("/api/analysis"):
            query = parse_qs(urlparse(self.path).query)
            path = (query.get("path") or [""])[0]
            item = APP.find_item(path)
            if item is None:
                self._send_json({"ok": False, "error": "找不到这个条目", "found": False}, 404)
                return
            res = APP.get_analysis(item)
            self._send_json({"ok": True, "found": res is not None, "result": res})
            return
        if self.path.startswith("/api/"):
            self._send_json({"ok": False, "error": "未知接口"}, 404)
            return
        self._serve_static(self.path)

    def do_POST(self):
        try:
            body = self._read_json()
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/scan":
                started = APP.start_scan()
                self._send_json({"ok": True, "started": started,
                                 "message": "扫描已开始" if started else "扫描进行中"})
            elif path == "/api/analyze":
                item = None
                if body.get("path"):
                    item = APP.find_item(body["path"])
                if item is None and isinstance(body.get("item"), dict):
                    item = body["item"]
                if not isinstance(item, dict):
                    self._send_json({"ok": False, "error": "找不到这个条目，请重新扫描"}, 404)
                    return
                res = deep_analyze.analyze(item, APP.kb, APP.settings, force=bool(body.get("force")))
                APP.remember_analysis(item.get("path") or "", res)
                self._send_json(res)
            elif path == "/api/ask":
                item = APP.find_item(str(body.get("path") or "")) if body.get("path") else None
                if item is None:
                    self._send_json({"ok": False, "error": "找不到这个条目，请重新扫描"}, 404)
                    return
                history = body.get("history") if isinstance(body.get("history"), list) else []
                previous = APP.get_analysis(item) or {}
                model_analysis = previous.get("model") if isinstance(previous, dict) else None
                res = deep_analyze.ask(item, body.get("question"), history, APP.kb,
                                       APP.settings, model_analysis)
                self._send_json(res)
            elif path == "/api/analyze/batch":
                res = APP.start_batch(force=bool(body.get("force")), scope=str(body.get("scope") or "unmatched"))
                self._send_json(res)
            elif path == "/api/analyze/cancel":
                self._send_json(APP.cancel_batch())
            elif path == "/api/knowledge/sync":
                url = (body.get("manifestUrl") or APP.settings.get("manifestUrl") or "").strip()
                if not url:
                    self._send_json({"ok": False, "error": "请先在设置里填写知识包 manifest 地址"})
                    return
                try:
                    meta = APP.kb.sync(url)
                    APP.knowledge_notice = "手动同步：知识包 %s（%s 条，%s）" % (
                        meta.get("version"), meta.get("entryCount"), meta.get("syncedAt") or "")
                    with APP.lock:
                        items = copy.deepcopy(APP.state.get("items") or [])
                    if items:
                        deep_engine.enrich_with_knowledge(items, APP.kb)
                        items.sort(key=lambda x: (not x.get("needsDeep"), -(x.get("sizeBytes") or 0)))
                        APP.update_state(items=items)
                    self._send_json({"ok": True, "knowledge": meta, "notice": APP.knowledge_notice})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/settings":
                allowed = ("manifestUrl", "modelMode", "builtinModel", "modelEndpoint",
                           "modelName", "modelEnabled", "modelTimeout", "autoSyncKnowledge",
                           "includeLibraryCaches", "includeAppSupport", "includeContainers", "includeLibraryExtras", "includePreferences", "extraScanDirs")
                old = dict(APP.settings)
                new = dict(old)
                for k in allowed:
                    if k in body:
                        new[k] = body[k]
                if "modelApiKey" in body and body.get("modelApiKey") not in (None, "", "__KEEP__"):
                    new["modelApiKey"] = str(body.get("modelApiKey"))
                elif body.get("clearApiKey"):
                    new["modelApiKey"] = ""
                if new.get("modelMode") not in ("builtin", "external"):
                    new["modelMode"] = "builtin"
                if new.get("builtinModel") not in runtime.MODEL_SPECS:
                    new["builtinModel"] = runtime.DEFAULT_MODEL_KEY
                new["modelEnabled"] = bool(new.get("modelEnabled"))
                new["autoSyncKnowledge"] = bool(new.get("autoSyncKnowledge"))
                new["includeLibraryCaches"] = bool(new.get("includeLibraryCaches"))
                if "includeAppSupport" in new:
                    new["includeAppSupport"] = bool(new.get("includeAppSupport"))
                if "includeContainers" in new:
                    new["includeContainers"] = bool(new.get("includeContainers"))
                if "includeLibraryExtras" in new:
                    new["includeLibraryExtras"] = bool(new.get("includeLibraryExtras"))
                if "includePreferences" in new:
                    new["includePreferences"] = bool(new.get("includePreferences"))
                    extra = new.get("extraScanDirs")
                    if isinstance(extra, str):
                        extra = extra.splitlines()
                    if not isinstance(extra, list):
                        extra = []
                    new["extraScanDirs"] = [str(x).strip() for x in extra if str(x).strip()]
                    try:
                        new["modelTimeout"] = max(5, min(300, int(new.get("modelTimeout") or 90)))
                    except (TypeError, ValueError):
                        new["modelTimeout"] = 90
                    APP.settings = store.save_settings(new)
                    if (old.get("modelMode") == "builtin" and new.get("modelMode") == "external") or (
                            old.get("builtinModel") != new.get("builtinModel") and new.get("modelMode") == "builtin"):
                        runtime.stop()
                    self._send_json({"ok": True, "settings": APP.public_settings()})
            elif path == "/api/report/export":
                try:
                    items_now = APP.state.get("items") or []
                    res = report_mod.export(items_now)
                    self._send_json({"ok": True, "path": res["path"], "htmlPath": res.get("htmlPath") or "",
                                     "count": res["count"], "residueCount": res["residueCount"]})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/knowledge/candidates/export":
                try:
                    res = candidates.export_pack()
                    self._send_json({"ok": True, "count": res["count"],
                                     "path": res["path"], "version": res["version"]})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/knowledge/candidates/update":
                try:
                    cid = str(body.get("id") or "")
                    entry = candidates.update_candidate(cid, body)
                    self._send_json({"ok": True, "candidate": entry,
                                     "count": candidates.count_candidates()})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/knowledge/candidates/delete":
                try:
                    cid = str(body.get("id") or "")
                    count = candidates.delete_candidate(cid)
                    self._send_json({"ok": True, "count": count})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/knowledge/candidates/merge":
                try:
                    cid = str(body.get("id") or "")
                    patch = {k: body.get(k) for k in candidates.EDITABLE_FIELDS if k in body}
                    res = candidates.merge_candidate(cid, APP.kb, patch)
                    self._send_json({"ok": True, "entry": res["entry"],
                                     "count": res["count"]})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/model/prepare":
                st = runtime.start_async()
                self._send_json({"ok": True, "runtime": st})
            elif path == "/api/model/stop":
                st = runtime.stop()
                self._send_json({"ok": True, "runtime": st})
            elif path == "/api/model/cancel":
                st = runtime.cancel_download()
                self._send_json({"ok": True, "runtime": st})
            elif path == "/api/reveal":
                target = str(body.get("path") or "")
                if not target or not os.path.exists(target):
                    self._send_json({"ok": False, "error": "路径不存在"}, 404)
                    return
                subprocess.Popen(["/usr/bin/open", "-R", target])
                self._send_json({"ok": True})
            elif path == "/api/open-support":
                store.ensure_support()
                subprocess.Popen(["/usr/bin/open", store.SUPPORT])
                self._send_json({"ok": True})
            elif path == "/api/open-url":
                target = str(body.get("url") or "").strip()
                if not target.startswith("https://github.com/baikaylyn/DeepCleanGent/"):
                    self._send_json({"ok": False, "error": "只允许打开 DeepCleanGent 的 GitHub 链接"})
                    return
                subprocess.Popen(["/usr/bin/open", target])
                self._send_json({"ok": True})
            elif path == "/api/pick-folder":
                try:
                    proc = subprocess.run(
                        ["/usr/bin/osascript", "-e",
                         'POSIX path of (choose folder with prompt "选择要纳入只读扫描的目录")'],
                        capture_output=True, text=True, timeout=300,
                    )
                except subprocess.TimeoutExpired:
                    self._send_json({"ok": False, "error": "选择目录超时"})
                    return
                chosen = (proc.stdout or "").strip()
                if proc.returncode != 0 or not chosen:
                    self._send_json({"ok": False, "error": "已取消选择"})
                    return
                chosen = os.path.normpath(chosen)
                self._send_json({"ok": True, "path": chosen, "exists": os.path.isdir(chosen)})
            elif path == "/api/quit":
                self._send_json({"ok": True})

                def _bye():
                    try:
                        runtime.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    os._exit(0)

                threading.Timer(0.2, _bye).start()
            else:
                self._send_json({"ok": False, "error": "未知接口"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"ok": False, "error": str(exc)}, 500)


def main():
    global APP
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file", default="")
    args = parser.parse_args()

    store.ensure_support()
    try:
        runtime.cleanup_stale()
    except Exception:  # noqa: BLE001
        pass

    def _on_term(signum, frame):  # noqa: ARG001
        try:
            runtime.stop()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _on_term)
        except Exception:  # noqa: BLE001
            pass
    APP = AppState()
    try:
        APP.start_auto_knowledge_sync()
    except Exception:  # noqa: BLE001
        pass
    # 模型已经下载过时自动启动，让内置模型像本机常驻小助手一样可用；
    # 首次使用仍需用户在设置里确认下载约 1.1 GB 的模型。
    try:
        s0 = APP.settings
        if (s0.get("modelEnabled") and (s0.get("modelMode") or "builtin") == "builtin"
                and runtime.model_ready() and runtime.find_llama_server()):
            runtime.start_async()
    except Exception:  # noqa: BLE001
        pass
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    actual = server.server_address[1]
    if args.port_file:
        tmp = args.port_file + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(str(actual))
            os.replace(tmp, args.port_file)
        except OSError:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()