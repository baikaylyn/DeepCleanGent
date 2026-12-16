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

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import store  # noqa: E402
import knowledge as knowledge_mod  # noqa: E402
import deep_engine  # noqa: E402
import deep_analyze  # noqa: E402
import runtime  # noqa: E402
import candidates  # noqa: E402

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
        }
        self.scan_thread = None

    def update_state(self, **kwargs):
        with self.lock:
            for k, v in kwargs.items():
                self.state[k] = v
            self.state["count"] = len(self.state.get("items") or [])

    def snapshot(self):
        with self.lock:
            out = copy.deepcopy(self.state)
        out["knowledge"] = dict(self.kb.meta)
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

    def find_item(self, path):
        with self.lock:
            for it in self.state.get("items") or []:
                if it.get("path") == path:
                    return copy.deepcopy(it)
        return None


APP = None


class Handler(BaseHTTPRequestHandler):
    server_version = "DeepCleanGent/0.2"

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
        if self.path.startswith("/api/model/status"):
            self._send_json({"ok": True, "runtime": runtime.status()})
            return
        if self.path.startswith("/api/knowledge/candidates"):
            entries = candidates.list_candidates()
            self._send_json({"ok": True, "count": len(entries), "candidates": entries})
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
                res = deep_analyze.analyze(item, APP.kb, APP.settings)
                self._send_json(res)
            elif path == "/api/knowledge/sync":
                url = (body.get("manifestUrl") or APP.settings.get("manifestUrl") or "").strip()
                if not url:
                    self._send_json({"ok": False, "error": "请先在设置里填写知识包 manifest 地址"})
                    return
                try:
                    meta = APP.kb.sync(url)
                    self._send_json({"ok": True, "knowledge": meta})
                except Exception as exc:  # noqa: BLE001
                    self._send_json({"ok": False, "error": str(exc)})
            elif path == "/api/settings":
                allowed = ("manifestUrl", "modelMode", "builtinModel", "modelEndpoint",
                           "modelName", "modelEnabled", "modelTimeout")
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
                try:
                    new["modelTimeout"] = max(5, min(300, int(new.get("modelTimeout") or 90)))
                except (TypeError, ValueError):
                    new["modelTimeout"] = 90
                APP.settings = store.save_settings(new)
                if (old.get("modelMode") == "builtin" and new.get("modelMode") == "external") or (
                        old.get("builtinModel") != new.get("builtinModel") and new.get("modelMode") == "builtin"):
                    runtime.stop()
                self._send_json({"ok": True, "settings": APP.public_settings()})
            elif path == "/api/knowledge/candidates/export":
                try:
                    res = candidates.export_pack()
                    self._send_json({"ok": True, "count": res["count"],
                                     "path": res["path"], "version": res["version"]})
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