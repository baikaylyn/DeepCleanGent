import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import knowledge  # noqa: E402
import model  # noqa: E402
import large  # noqa: E402


class TestKnowledge(unittest.TestCase):
    def test_bundled_matches_dot_local(self):
        kb = knowledge.KnowledgeBase()
        matches = kb.lookup(".local", os.path.expanduser("~/.local"), "用户级工具安装目录", "pip --user")
        self.assertTrue(matches)
        self.assertEqual(matches[0]["id"], "dot-local")

    def test_sync_manifest_and_sha(self):
        tmp = tempfile.mkdtemp()
        pack = {
            "version": "test-1",
            "entries": [{
                "id": "fake-tool", "title": "Fake Tool", "dirNames": ["faketool"],
                "owner": "Fake", "purpose": "测试用", "deleteImpact": "可删",
                "confidence": "high",
            }],
        }
        pack_bytes = json.dumps(pack, ensure_ascii=False).encode("utf-8")
        sha = hashlib.sha256(pack_bytes).hexdigest()
        manifest = {"version": "test-1", "fileUrl": "/pack.json", "sha256": sha}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = (json.dumps(manifest).encode("utf-8") if self.path == "/manifest.json"
                        else pack_bytes)
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        old = (knowledge.KNOWLEDGE_DIR, knowledge.SYNCED_PATH, knowledge.META_PATH, knowledge.BUNDLED_PATH)
        try:
            knowledge.KNOWLEDGE_DIR = tmp
            knowledge.SYNCED_PATH = os.path.join(tmp, "knowledge.json")
            knowledge.META_PATH = os.path.join(tmp, "meta.json")
            kb = knowledge.KnowledgeBase()
            meta = kb.sync("http://127.0.0.1:%d/manifest.json" % port)
            self.assertEqual(meta["version"], "test-1")
            self.assertEqual(meta["syncedEntryCount"], 1)
            self.assertIn("fake-tool", [e["id"] for e in kb.entries])
        finally:
            srv.shutdown()
            knowledge.KNOWLEDGE_DIR, knowledge.SYNCED_PATH, knowledge.META_PATH, knowledge.BUNDLED_PATH = old
            shutil.rmtree(tmp, ignore_errors=True)


class TestModel(unittest.TestCase):
    def test_endpoint_url(self):
        self.assertEqual(model.endpoint_url("http://127.0.0.1:11434"),
                         "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(model.endpoint_url("http://127.0.0.1:8080/v1"),
                         "http://127.0.0.1:8080/v1/chat/completions")

    def test_builtin_mode_requires_running_model(self):
        # 未启动内置模型时应给出明确中文提示，而不是去连外部接口
        try:
            model.analyze_item({"name": "x", "path": "/tmp/x"}, [],
                               {"modelMode": "builtin", "modelEnabled": True})
            self.fail("应抛出未启动提示")
        except RuntimeError as exc:
            self.assertIn("内置", str(exc))

    def test_analyze_with_mock_local_server(self):
        answer = {
            "owner": "测试工具", "purpose": "测试用途", "whyLeft": "测试原因",
            "deleteImpact": "可删除", "confidence": "medium",
            "basis": ["本地证据"], "needsMoreEvidence": False,
        }

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                body = json.dumps({"choices": [{"message": {
                    "content": "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
                }}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            settings = {
                "modelMode": "external",
                "modelEndpoint": "http://127.0.0.1:%d" % port,
                "modelName": "mock-model", "modelEnabled": True, "modelTimeout": 10,
            }
            res = model.analyze_item({"name": "x", "path": "/tmp/x", "kind": "数据"}, [], settings)
            self.assertEqual(res["owner"], "测试工具")
            self.assertEqual(res["confidence"], "medium")
            self.assertTrue(res["purpose"])
        finally:
            srv.shutdown()


class TestHiddenAttribution(unittest.TestCase):
    def test_local_breaks_down_generators(self):
        tmp = tempfile.mkdtemp()
        try:
            root = os.path.join(tmp, ".local")
            os.makedirs(os.path.join(root, "share", "eden", "nand"))
            os.makedirs(os.path.join(root, "share", "demo-toolchain", "sdk", "platforms", "android-34"))
            os.makedirs(os.path.join(root, "lib", "python3.14", "site-packages", "foo-1.0.dist-info"))
            os.makedirs(os.path.join(root, "bin"))
            open(os.path.join(root, "bin", "gh"), "w").write("x")
            os.makedirs(os.path.join(root, "tmp"))
            open(os.path.join(root, "tmp", "gh.zip"), "w").write("x")
            res = large._hidden_dir_attribution(".local", root, 12345)
            self.assertIsNotNone(res)
            _, _, what, why = res
            self.assertIn("pip", what)
            self.assertIn("Eden", what)
            self.assertIn("demo", what)
            self.assertIn("不建议直接删整个", why)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

class TestCandidates(unittest.TestCase):
    def test_record_dedupe_and_export(self):
        import candidates
        tmp = tempfile.mkdtemp()
        old = candidates.CANDIDATES_PATH
        try:
            candidates.CANDIDATES_PATH = os.path.join(tmp, "candidates.json")
            item = {"name": "SomeAppCache", "path": "/Users/demo/Library/Application Support/SomeAppCache"}
            result = {
                "owner": "SomeApp", "purpose": "测试应用的缓存目录",
                "whyLeft": "应用卸载后残留", "deleteImpact": "可安全删除",
                "confidence": "high", "basis": ["目录名包含应用名"],
            }
            first = candidates.record_candidate(item, result)
            self.assertEqual(first["owner"], "SomeApp")
            self.assertEqual(first["source"], "model-candidate")
            self.assertEqual(first["confidence"], "high")
            candidates.record_candidate(item, result)
            self.assertEqual(candidates.count_candidates(), 1)
            out = candidates.export_pack(dest_dir=tmp)
            self.assertEqual(out["count"], 1)
            with open(out["path"], "r", encoding="utf-8") as fh:
                pack = json.load(fh)
            self.assertEqual(pack["entries"][0]["dirNames"], ["SomeAppCache"])
        finally:
            candidates.CANDIDATES_PATH = old
            shutil.rmtree(tmp, ignore_errors=True)
