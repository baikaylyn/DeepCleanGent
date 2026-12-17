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

    def test_bundled_pack_covers_caches_and_dev_dirs(self):
        kb = knowledge.KnowledgeBase()
        self.assertGreaterEqual(len(kb.entries), 40)
        cases = {
            ("Caches/com.apple.helpd", "~/.library/caches/com.apple.helpd"): "caches-helpd",
            ("Caches/GeoServices", "~/Library/Caches/GeoServices"): "caches-geoservices",
            ("Caches/com.apple.appstoreagent", "~/Library/Caches/com.apple.appstoreagent"): "caches-appstoreagent",
            ("Caches/typescript", "~/Library/Caches/typescript"): "caches-typescript",
            (".trae-cn", "~/.trae-cn"): "dot-trae-cn",
            (".codex", "~/.codex"): "dot-codex",
            (".wxapplet", "~/.wxapplet"): "dot-wxapplet",
            (".platformio", "~/.platformio"): "dot-platformio",
            (".espressif", "~/.espressif"): "dot-espressif",
            ("wocloud", "~/Library/Application Support/wocloud"): "wocloud",
        }
        for (name, path), eid in cases.items():
            hits = kb.lookup(name, os.path.expanduser(path))
            self.assertTrue(hits, "没有匹配到 %s" % name)
            self.assertEqual(hits[0]["id"], eid, "匹配错条目：%s" % name)
        self.assertGreaterEqual(len(kb.entries), 100)
        for name, eid in [(".claude", "dot-claude"), (".ssh", "dot-ssh"), ("Homebrew", "caches-homebrew"),
                          ("ms-playwright", "caches-ms-playwright"), ("go-build", "caches-go-build"),
                          ("com.tencent.xinWeChat", "caches-wechat")]:
            hits = kb.lookup(name, os.path.expanduser("~/Library/Caches/" + name))
            self.assertTrue(hits, "没有匹配到 %s" % name)
            self.assertEqual(hits[0]["id"], eid, "匹配错条目：%s" % name)
        ids = [e["id"] for e in kb.entries]
        self.assertEqual(len(ids), len(set(ids)))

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
        from unittest import mock
        import runtime
        with mock.patch.object(runtime, "status", return_value={"state": "stopped"}):
            try:
                model.analyze_item({"name": "x", "path": "/tmp/x"}, [],
                                   {"modelMode": "builtin", "modelEnabled": True})
                self.fail("应抛出未启动提示")
            except RuntimeError as exc:
                self.assertIn("内置", str(exc))

    def test_apply_attribution_promotes_local_owner(self):
        item = {
            "name": ".trae", "path": "/tmp/.trae",
            "attributionHint": {
                "owner": "Trae CN", "confidence": "high",
                "basis": "本机已安装应用匹配：Trae CN",
                "purpose": "这是「Trae CN」在本机生成或使用的数据/配置目录。",
            },
        }
        parsed = {
            "owner": "无法确定", "purpose": "无法确定",
            "whyLeft": "无法确定", "deleteImpact": "无法确定",
            "confidence": "low", "basis": [], "needsMoreEvidence": True,
        }
        out = model._apply_attribution(item, parsed)
        self.assertEqual(out["owner"], "Trae CN")
        self.assertEqual(out["confidence"], "high")
        self.assertFalse(out["needsMoreEvidence"])
        self.assertIn("Trae CN", out["purpose"])
        self.assertIn("Trae CN", out["deleteImpact"])
        # 没有本地候选且模型也答不出时，给出明确的“缺线索”结论
        raw = {"owner": "无法确定", "purpose": "", "whyLeft": "", "deleteImpact": "",
               "confidence": "low", "basis": [], "needsMoreEvidence": True}
        out2 = model._apply_attribution({}, raw)
        self.assertIn("无法确定", out2["owner"])
        self.assertEqual(out2["confidence"], "low")
        self.assertTrue(out2["needsMoreEvidence"])
        self.assertIn("本地线索不足", out2["purpose"])

    def test_ungrounded_guess_is_downgraded(self):
        item = {"name": "mystery-folder", "path": "/Users/demo/Library/Application Support/mystery-folder",
                "localHints": ["目录内容（前 1 项）：cache.dat"]}
        parsed = {"owner": "霍格沃茨之遗", "purpose": "游戏缓存", "whyLeft": "游戏卸载残留",
                  "deleteImpact": "可删", "confidence": "high", "basis": ["模型猜测"],
                  "needsMoreEvidence": False}
        out = model._apply_attribution(item, parsed)
        self.assertEqual(out["confidence"], "low")
        self.assertTrue(out["needsMoreEvidence"])
        self.assertIn("没有直接出现", out["basis"][0])
        self.assertIn("不能确认归属", out["purpose"])

    def test_grounded_owner_is_kept(self):
        item = {"name": "sky-data", "path": "/Users/demo/sky-data",
                "localHints": ["项目元数据 package.json：name=SkyNotes；description=笔记工具"]}
        parsed = {"owner": "SkyNotes", "purpose": "本地数据", "whyLeft": "运行时生成",
                  "deleteImpact": "可能影响配置", "confidence": "medium", "basis": ["package.json"],
                  "needsMoreEvidence": False}
        out = model._apply_attribution(item, parsed)
        self.assertEqual(out["owner"], "SkyNotes")
        self.assertEqual(out["confidence"], "medium")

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
            res = model.analyze_item({"name": "x", "path": "/tmp/x", "kind": "数据",
                                      "localHints": ["本机已安装应用匹配：测试工具"]}, [], settings)
            self.assertEqual(res["owner"], "测试工具")
            self.assertEqual(res["confidence"], "medium")
            self.assertTrue(res["purpose"])
        finally:
            srv.shutdown()


class TestFollowUpQuestion(unittest.TestCase):
    def test_answer_question_sends_evidence_history_and_redacts_home(self):
        captured = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                captured["req"] = json.loads(self.rfile.read(n).decode("utf-8"))
                body = json.dumps({"choices": [{"message": {
                    "content": "```\n这是 DemoApp 的缓存，删掉后会重新生成，不影响登录配置。\n```"
                }}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), H)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            settings = {
                "modelMode": "external",
                "modelEndpoint": "http://127.0.0.1:%d" % srv.server_address[1],
                "modelName": "mock-model", "modelEnabled": True, "modelTimeout": 10,
            }
            home = os.path.expanduser("~")
            item = {
                "name": "DemoAppCache",
                "path": home + "/Library/Application Support/DemoAppCache",
                "kind": "应用数据",
                "localHints": ["本机已安装应用匹配：DemoApp"],
                "evidence": ["本机安装应用：DemoApp"],
                "attributionHint": {
                    "owner": "DemoApp", "confidence": "high",
                    "basis": "本机已安装应用匹配",
                    "purpose": "DemoApp 的缓存目录",
                },
            }
            matches = [{"title": "DemoApp", "owner": "DemoApp", "purpose": "缓存"}]
            history = [
                {"role": "user", "content": "它是什么？"},
                {"role": "assistant", "content": "它是 DemoApp 的数据目录。"},
            ]
            ans = model.answer_question(
                item, matches, "能直接删吗？", history, settings,
                analysis={"owner": "DemoApp", "purpose": "缓存目录", "confidence": "high",
                          "basis": ["本机已安装应用匹配"]},
            )
            self.assertIn("DemoApp", ans)
            req = captured["req"]
            self.assertEqual(req["model"], "mock-model")
            self.assertEqual(req["max_tokens"], 600)
            msgs = req["messages"]
            self.assertEqual(msgs[0]["role"], "system")
            self.assertIn("existingModelAnalysis", msgs[0]["content"])
            self.assertIn("DemoApp", msgs[0]["content"])
            self.assertIn("~/Library/Application Support/DemoAppCache", msgs[0]["content"])
            self.assertNotIn(home, msgs[0]["content"])
            self.assertEqual(msgs[1]["content"], "它是什么？")
            self.assertEqual(msgs[2]["role"], "assistant")
            self.assertEqual(msgs[-1], {"role": "user", "content": "能直接删吗？"})
        finally:
            srv.shutdown()
            srv.server_close()

    def test_deep_analyze_ask_validation_and_result(self):
        import deep_analyze
        from unittest import mock
        item = {"name": "Demo", "path": "/tmp/Demo"}
        settings = {"modelMode": "external", "modelEndpoint": "http://127.0.0.1:1",
                    "modelName": "m", "modelEnabled": True}
        self.assertFalse(deep_analyze.ask(item, "   ", [], None, settings)["ok"])
        self.assertIn("500", deep_analyze.ask(item, "问" * 501, [], None, settings)["error"])
        self.assertIn("未启用", deep_analyze.ask(item, "能删吗", [], None,
                                             {"modelEnabled": False})["error"])
        with mock.patch.object(model, "answer_question", return_value="这是回答") as m:
            res = deep_analyze.ask(item, "  能删吗？ ", [{"role": "user", "content": "x"}],
                                   None, settings)
            self.assertTrue(res["ok"])
            self.assertEqual(res["answer"], "这是回答")
            self.assertEqual(res["question"], "能删吗？")
            self.assertEqual(m.call_args[0][2], "能删吗？")
            self.assertEqual(m.call_args[0][3], [{"role": "user", "content": "x"}])
        with mock.patch.object(model, "answer_question", side_effect=RuntimeError("模型未启动")):
            res = deep_analyze.ask(item, "能删吗", [], None, settings)
            self.assertFalse(res["ok"])
            self.assertIn("模型未启动", res["error"])


class TestAnswerCleaning(unittest.TestCase):
    def test_clean_answer_collapses_repeated_phrases(self):
        raw = "这个目录包含任务工作区、文件缓存、文件缓存、文件缓存、文件缓存。\n\n\n重复句。重复句。重复句。"
        out = model._clean_answer(raw)
        self.assertIn("文件缓存。", out)
        self.assertEqual(out.count("文件缓存"), 1)
        self.assertEqual(out.count("重复句。"), 1)

    def test_guard_answer_adds_warning_for_absolute_privacy_claim(self):
        out = model._guard_answer("里面会有登录信息吗？", "这些内容不会包含登录信息。")
        self.assertIn("无法证明绝对不含登录凭据", out)
        hedged = model._guard_answer("里面会有登录信息吗？", "目录证据中未直接看到登录信息，建议检查配置文件。")
        self.assertNotIn("无法证明绝对不含登录凭据", hedged)


class TestAskEndpoint(unittest.TestCase):
    def test_ask_route_finds_item_and_returns_answer(self):
        import server
        import urllib.error
        import urllib.request

        class ModelH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                body = json.dumps({"choices": [{"message": {
                    "content": "Mock 追问回答：这是缓存，可重新生成。"
                }}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        model_srv = HTTPServer(("127.0.0.1", 0), ModelH)
        threading.Thread(target=model_srv.serve_forever, daemon=True).start()
        old_app = getattr(server, "APP", None)
        api_srv = None
        try:
            app_state = server.AppState()
            app_state.settings = {
                "modelMode": "external",
                "modelEndpoint": "http://127.0.0.1:%d" % model_srv.server_address[1],
                "modelName": "mock-model", "modelEnabled": True, "modelTimeout": 10,
            }
            item = {"name": "DemoCache", "path": "/tmp/DemoCache", "kind": "缓存",
                    "evidence": ["本机已安装应用匹配：Demo"], "attributionHint": {"owner": "Demo"}}
            app_state.update_state(items=[item], count=1, totalBytes=1)
            server.APP = app_state
            api_srv = HTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=api_srv.serve_forever, daemon=True).start()
            base = "http://127.0.0.1:%d" % api_srv.server_address[1]

            req = urllib.request.Request(
                base + "/api/ask",
                data=json.dumps({"path": "/tmp/DemoCache", "question": "能删吗？",
                                 "history": [{"role": "user", "content": "它是什么"}]}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(res.get("ok"))
            self.assertIn("Mock 追问回答", res.get("answer"))
            self.assertEqual(res.get("path"), "/tmp/DemoCache")

            bad = urllib.request.Request(
                base + "/api/ask",
                data=json.dumps({"path": "/tmp/NotScanned", "question": "x"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad, timeout=10)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            if api_srv is not None:
                api_srv.shutdown()
                api_srv.server_close()
            model_srv.shutdown()
            model_srv.server_close()
            server.APP = old_app


class TestScanHistory(unittest.TestCase):
    def test_annotate_and_record_first_second_and_removed(self):
        import history
        import tempfile
        MB = 1024 * 1024
        with tempfile.TemporaryDirectory() as td:
            hp = os.path.join(td, "history.json")
            items1 = [
                {"name": "A", "path": "/tmp/A", "sizeBytes": 100 * MB,
                 "attributionHint": {"owner": "AppA"}},
                {"name": "B", "path": "/tmp/B", "sizeBytes": 200 * MB,
                 "attributionHint": {"owner": "AppB"}},
            ]
            s1 = history.annotate_and_record(items1, at=1000, path=hp)
            self.assertTrue(s1["firstScan"])
            self.assertEqual(s1["newCount"], 0)
            self.assertEqual([x["historyChange"]["state"] for x in items1], ["baseline", "baseline"])
            self.assertTrue(os.path.exists(hp))

            items2 = [
                {"name": "A", "path": "/tmp/A", "sizeBytes": 100 * MB,
                 "attributionHint": {"owner": "AppA"}},
                {"name": "B", "path": "/tmp/B", "sizeBytes": 250 * MB,
                 "attributionHint": {"owner": "AppB"}},
                {"name": "C", "path": "/tmp/C", "sizeBytes": 50 * MB,
                 "attributionHint": {"owner": "AppC"}},
            ]
            s2 = history.annotate_and_record(items2, at=2000, path=hp)
            self.assertFalse(s2["firstScan"])
            self.assertEqual(s2["previousAt"], 1000)
            self.assertEqual(s2["newCount"], 1)
            self.assertEqual(s2["grownCount"], 1)
            self.assertEqual(s2["shrankCount"], 0)
            self.assertEqual(s2["changedCount"], 2)
            self.assertEqual(s2["deltaBytes"], 100 * MB)
            self.assertEqual(items2[0]["historyChange"]["state"], "same")
            self.assertEqual(items2[1]["historyChange"]["state"], "grown")
            self.assertEqual(items2[1]["historyChange"]["deltaBytes"], 50 * MB)
            self.assertEqual(items2[2]["historyChange"]["state"], "new")
            self.assertEqual(items2[2]["historyChange"]["deltaBytes"], 50 * MB)

            items3 = [
                {"name": "A", "path": "/tmp/A", "sizeBytes": 100 * MB},
                {"name": "B", "path": "/tmp/B", "sizeBytes": 200 * MB},
            ]
            s3 = history.annotate_and_record(items3, at=3000, path=hp)
            self.assertEqual(s3["shrankCount"], 1)
            self.assertEqual(items3[1]["historyChange"]["state"], "shrank")
            self.assertEqual(items3[1]["historyChange"]["deltaBytes"], -50 * MB)
            self.assertEqual(s3["removedCount"], 1)
            self.assertEqual(s3["removed"][0]["name"], "C")
            self.assertEqual(s3["removedBytes"], 50 * MB)

    def test_small_size_noise_is_same_and_missing_owner_tolerated(self):
        import history
        import tempfile
        MB = 1024 * 1024
        with tempfile.TemporaryDirectory() as td:
            hp = os.path.join(td, "history.json")
            history.annotate_and_record([{"name": "A", "path": "/tmp/A", "sizeBytes": 100 * MB}], at=1, path=hp)
            items = [{"name": "A", "path": "/tmp/A", "sizeBytes": 100 * MB + 100 * 1024}]
            s = history.annotate_and_record(items, at=2, path=hp)
            self.assertEqual(s["changedCount"], 0)
            self.assertEqual(s["sameCount"], 1)
            self.assertEqual(items[0]["historyChange"]["state"], "same")

    def test_corrupt_history_and_snapshot_limit(self):
        import history
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            hp = os.path.join(td, "history.json")
            with open(hp, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            s = history.annotate_and_record([{"name": "A", "path": "/tmp/A", "sizeBytes": 10}], at=1, path=hp)
            self.assertTrue(s["firstScan"])
            for i in range(2, 14):
                history.annotate_and_record(
                    [{"name": "A", "path": "/tmp/A", "sizeBytes": 10 * 1024 * 1024 + i}],
                    at=i, path=hp)
            snaps = history._load(hp)
            self.assertEqual(len(snaps), history.MAX_SNAPSHOTS)
            self.assertEqual(snaps[-1]["at"], 13)


class TestAttributionCopy(unittest.TestCase):
    def test_model_apply_uses_attribution_delete_impact(self):
        import model
        parsed = {"owner": "无法确定", "purpose": "x", "whyLeft": "y",
                  "deleteImpact": "z", "confidence": "low", "basis": []}
        item = {"attributionHint": {
            "owner": "macOS 帮助系统", "confidence": "high", "basis": "知识包命中",
            "purpose": "帮助缓存", "whyLeft": "系统自动生成", "deleteImpact": "可以删除，会重新生成",
        }}
        res = model._apply_attribution(item, parsed)
        self.assertEqual(res["owner"], "macOS 帮助系统")
        self.assertEqual(res["purpose"], "帮助缓存")
        self.assertEqual(res["whyLeft"], "系统自动生成")
        self.assertEqual(res["deleteImpact"], "可以删除，会重新生成")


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

    def test_same_name_different_paths_get_unique_ids(self):
        import candidates
        tmp = tempfile.mkdtemp()
        old = candidates.CANDIDATES_PATH
        try:
            candidates.CANDIDATES_PATH = os.path.join(tmp, "candidates.json")
            res = {"owner": "Demo", "purpose": "缓存", "confidence": "medium"}
            a = candidates.record_candidate({"name": "Cache", "path": "/Users/demo/A/Cache"}, res)
            b = candidates.record_candidate({"name": "Cache", "path": "/Users/demo/B/Cache"}, res)
            self.assertEqual(len(candidates.list_candidates()), 2)
            self.assertNotEqual(a["id"], b["id"])
            self.assertTrue(a["id"].startswith("candidate-cache"))
            self.assertTrue(b["id"].startswith("candidate-cache-"))
            # 同一路径重复记录只更新，不新增，且 id 保持稳定
            a2 = candidates.record_candidate({"name": "Cache", "path": "/Users/demo/A/Cache"}, {"owner": "Demo2"})
            self.assertEqual(a2["id"], a["id"])
            self.assertEqual(len(candidates.list_candidates()), 2)
            self.assertEqual({x["id"] for x in candidates.list_candidates()}, {a["id"], b["id"]})
        finally:
            candidates.CANDIDATES_PATH = old
            shutil.rmtree(tmp, ignore_errors=True)


class TestCandidatesManage(unittest.TestCase):
    def test_update_delete_merge_local(self):
        import candidates
        import knowledge as knowledge_mod
        tmp = tempfile.mkdtemp()
        old_cand = candidates.CANDIDATES_PATH
        old_kdir = knowledge_mod.KNOWLEDGE_DIR
        old_synced = knowledge_mod.SYNCED_PATH
        old_meta = knowledge_mod.META_PATH
        old_bundled = knowledge_mod.BUNDLED_PATH
        try:
            candidates.CANDIDATES_PATH = os.path.join(tmp, "candidates.json")
            knowledge_mod.KNOWLEDGE_DIR = os.path.join(tmp, "knowledge")
            knowledge_mod.SYNCED_PATH = os.path.join(tmp, "knowledge", "knowledge.json")
            knowledge_mod.META_PATH = os.path.join(tmp, "knowledge", "meta.json")
            item = {"name": "DemoAppCache", "path": "/Users/demo/Library/Application Support/DemoAppCache"}
            candidates.record_candidate(item, {"owner": "DemoApp", "purpose": "缓存", "confidence": "medium"})
            cid = candidates.list_candidates()[0]["id"]
            updated = candidates.update_candidate(cid, {"owner": "DemoApp 桌面版", "confidence": "high"})
            self.assertEqual(updated["owner"], "DemoApp 桌面版")
            self.assertEqual(updated["confidence"], "high")
            kb = knowledge_mod.KnowledgeBase()
            merged = candidates.merge_candidate(cid, kb)
            self.assertEqual(merged["count"], 0)
            hits = kb.lookup("DemoAppCache", item["path"])
            self.assertTrue(hits)
            self.assertEqual(hits[0]["owner"], "DemoApp 桌面版")
            self.assertTrue(os.path.exists(os.path.join(knowledge_mod.KNOWLEDGE_DIR, "local.json")))
            # 删除候选
            candidates.record_candidate({"name": "OtherCache", "path": "/tmp/OtherCache"}, {"owner": "Other"})
            oid = candidates.list_candidates()[0]["id"]
            self.assertEqual(candidates.delete_candidate(oid), 0)
        finally:
            candidates.CANDIDATES_PATH = old_cand
            knowledge_mod.KNOWLEDGE_DIR = old_kdir
            knowledge_mod.SYNCED_PATH = old_synced
            knowledge_mod.META_PATH = old_meta
            knowledge_mod.BUNDLED_PATH = old_bundled
            shutil.rmtree(tmp, ignore_errors=True)


class TestLocalEvidence(unittest.TestCase):
    def test_app_name_exact_match_beats_bundle_substring(self):
        import local_evidence
        apps = [
            {"name": "WebGent", "bundleId": "com.workbuddy.webgent", "nameKey": "webgent",
             "bundleKey": "comworkbuddywebgent", "path": "/Applications/WebGent.app"},
            {"name": "WorkBuddy", "bundleId": "com.tencent.workbuddy.mac", "nameKey": "workbuddy",
             "bundleKey": "comtencentworkbuddymac", "path": "/Applications/WorkBuddy.app"},
        ]
        matched = local_evidence.match_installed_apps(".workbuddy", apps)
        self.assertEqual(matched[0][0]["name"], "WorkBuddy")
        self.assertEqual(matched[0][1], "workbuddy")

    def test_probe_collects_listing_config_and_app_match(self):
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, "plugins"))
            with open(os.path.join(tmp, "config.toml"), "w", encoding="utf-8") as fh:
                fh.write('model_provider = "openai"\nservice = "Codex CLI"\n')
            with open(os.path.join(tmp, "auth.json"), "w", encoding="utf-8") as fh:
                fh.write('{"token":"SHOULD_NOT_APPEAR"}')
            apps = [{
                "name": "Trae CN", "bundleId": "cn.trae.cn",
                "nameKey": "traecn", "bundleKey": "cntraecn", "path": "/Applications/Trae CN.app",
            }]
            item = {"name": ".trae", "path": tmp}
            hints = local_evidence.probe_item(item, apps=apps)
            joined = "\n".join(hints)
            self.assertIn("Trae CN", joined)
            self.assertIn("bundle id：cn.trae.cn", joined)
            self.assertIn("目录内容", joined)
            self.assertIn("config.toml", joined)
            self.assertIn("Codex CLI", joined)
            self.assertNotIn("SHOULD_NOT_APPEAR", joined)
            local_evidence.enrich_item(item, apps=apps)
            self.assertTrue(item["localHints"])
            self.assertEqual(item["evidence"][0], item["localHints"][0])
            self.assertEqual(item["attributionHint"]["owner"], "Trae CN")
            self.assertEqual(item["attributionHint"]["source"], "installedApp")
            # 幂等：重复 enrich 不应重复堆叠相同线索
            count_before = len(item["evidence"])
            local_evidence.enrich_item(item, apps=apps)
            self.assertEqual(len(item["evidence"]), count_before)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_vendor_token_does_not_mismatch(self):
        import local_evidence
        apps = [
            {"name": "App Store", "bundleId": "com.apple.AppStore", "nameKey": "appstore",
             "bundleKey": "comappleappstore", "path": "/System/Applications/App Store.app"},
            {"name": "Safari", "bundleId": "com.apple.Safari", "nameKey": "safari",
             "bundleKey": "comapplesafari", "path": "/Applications/Safari.app"},
        ]
        # com.apple.helpd 不是 App Store，不能仅凭 apple 厂商词误匹配
        self.assertEqual(local_evidence.match_installed_apps("com.apple.helpd", apps), [])
        hit = local_evidence.match_installed_apps("com.apple.Safari", apps)
        self.assertEqual(hit[0][0]["name"], "Safari")

    def test_reverse_dns_attribution(self):
        import local_evidence
        a = local_evidence.reverse_dns_attribution("com.apple.xyzhelper")
        self.assertIn("macOS 系统组件", a["owner"])
        self.assertIn("xyzhelper", a["owner"])
        self.assertIn("com.apple.xyzhelper", a["purpose"])
        self.assertEqual(a["source"], "reverseDns")
        b = local_evidence.reverse_dns_attribution("com.sikarugir.霍格沃茨之遗")
        self.assertIn("霍格沃茨之遗", b["owner"])
        self.assertIn("com.sikarugir.霍格沃茨之遗", b["purpose"])
        c = local_evidence.reverse_dns_attribution("com.netease.uuremote.server")
        self.assertIn("网易", c["owner"])
        self.assertIn("uuremote.server", c["owner"])
        self.assertEqual(local_evidence.reverse_dns_attribution("(null)"), {})
        # group. 前缀与 Apple 开发团队前缀也能识别
        g = local_evidence.reverse_dns_attribution("group.com.tencent.xinWeChat")
        self.assertIn("腾讯", g["owner"])
        self.assertIn("xinWeChat", g["owner"])
        team = local_evidence.reverse_dns_attribution("5ZSL2CJU2T.com.dingtalk.mac")
        self.assertIn("dingtalk", team["owner"])
        self.assertIn("com.dingtalk.mac", team["purpose"])
        # 知识包命中应能补上归属卡片，并优先于 reverseDns 的通用说明
        import knowledge as knowledge_mod
        import deep_engine
        kb = knowledge_mod.KnowledgeBase()
        item = {"name": "Caches/com.apple.helpd", "path": "/nonexistent/Library/Caches/com.apple.helpd",
                "kind": "应用缓存目录", "whatItIs": "缓存目录", "confidence": "low", "evidence": []}
        deep_engine.enrich_with_knowledge([item], kb)
        attr = item["attributionHint"]
        self.assertIn("帮助系统", attr["owner"])
        self.assertEqual(attr["source"], "knowledge")
        self.assertTrue(attr["deleteImpact"])

    def test_installation_status_annotations(self):
        import local_evidence
        apps = [{"name": "Foo", "bundleId": "com.example.foo", "nameKey": "foo",
                 "bundleKey": "comexamplefoo", "path": "/Applications/Foo.app"}]
        item = {"name": "com.example.foo", "path": "/nonexistent/com.example.foo"}
        local_evidence.enrich_item(item, apps=apps)
        self.assertEqual(item["attributionHint"]["source"], "installedApp")
        self.assertEqual(item["attributionHint"]["installStatus"]["state"], "installed")
        self.assertIn("/Applications/Foo.app", item["attributionHint"]["installStatus"]["note"])
        self.assertIn("建议保留", item["attributionHint"]["installStatus"]["advice"])
        unknown = {"name": "x", "path": "/nonexistent/x", "attributionHint": {
            "owner": "未知软件", "source": "knowledge", "confidence": "high", "bundleId": ""}}
        local_evidence.annotate_installation(unknown, apps=apps)
        self.assertEqual(unknown["attributionHint"]["installStatus"]["state"], "not_found")
        self.assertIn("可能已卸载", unknown["attributionHint"]["installStatus"]["advice"])
        system = {"name": "x", "path": "/nonexistent/x", "attributionHint": {
            "owner": "macOS 系统组件（geod）", "source": "reverseDns", "bundleId": "com.apple.geod"}}
        local_evidence.annotate_installation(system, apps=apps)
        self.assertEqual(system["attributionHint"]["installStatus"]["state"], "system")
        meta = {"name": "x", "path": "/nonexistent/x", "attributionHint": {
            "owner": "SkyNotes", "source": "metadata", "bundleId": ""}}
        local_evidence.annotate_installation(meta, apps=apps)
        self.assertEqual(meta["attributionHint"]["installStatus"]["state"], "project")
        # 别名匹配不能把微信开发者工具误配到 WeChat
        apps2 = apps + [
            {"name": "WeChat", "bundleId": "com.tencent.xinWeChat", "nameKey": "wechat",
             "bundleKey": "comtencentxinwechat", "path": "/Applications/WeChat.app"},
            {"name": "wechatwebdevtools", "bundleId": "com.github.Electron", "nameKey": "wechatwebdevtools",
             "bundleKey": "comgithubelectron", "path": "/Applications/wechatwebdevtools.app"},
        ]
        hit = local_evidence._match_owner_to_app("微信开发者工具（WeChat Web DevTools）", apps2)
        self.assertEqual(hit.get("name"), "wechatwebdevtools")

    def test_cache_key_changes_with_local_hints(self):
        import analysis_cache
        base = {"name": ".x", "path": "/tmp/.x", "sizeBytes": 1, "mtime": 1}
        k1 = analysis_cache.key_for(dict(base, localHints=[]), [], "m")
        k2 = analysis_cache.key_for(dict(base, localHints=["本机已安装应用匹配：X"]), [], "m")
        self.assertNotEqual(k1, k2)
        self.assertIn("autoSyncKnowledge", __import__("store").DEFAULT_SETTINGS)
        self.assertTrue(__import__("store").DEFAULT_SETTINGS["autoSyncKnowledge"])


class TestScanScope(unittest.TestCase):
    def test_library_caches_top_items(self):
        import deep_engine
        tmp = tempfile.mkdtemp()
        try:
            for name, size in [("big", 3000), ("small", 10), ("mid", 1500)]:
                d = os.path.join(tmp, name)
                os.makedirs(d)
                with open(os.path.join(d, "blob.bin"), "wb") as fh:
                    fh.write(b"x" * size)
            items = deep_engine.scan_library_caches(root=tmp, limit=2, min_bytes=100)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["path"], os.path.join(tmp, "big"))
            self.assertEqual(items[0]["location"], "libraryCaches")
            self.assertTrue(items[0]["name"].startswith("Caches/"))
            # 最小阈值过滤
            only_big = deep_engine.scan_library_caches(root=tmp, limit=5, min_bytes=2000)
            self.assertEqual([x["path"] for x in only_big], [os.path.join(tmp, "big")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_app_support_top_items_and_attribution(self):
        import deep_engine
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            for name, size in [("com.example.bigapp", 3000), ("tiny", 10), ("com.apple.midapp", 1500)]:
                d = os.path.join(tmp, name)
                os.makedirs(d)
                with open(os.path.join(d, "data.db"), "wb") as fh:
                    fh.write(b"x" * size)
            os.makedirs(os.path.join(tmp, ".hidden-big"))
            with open(os.path.join(tmp, ".hidden-big", "blob.bin"), "wb") as fh:
                fh.write(b"y" * 4000)
            items = deep_engine.scan_app_support(root=tmp, limit=2, min_bytes=100)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["path"], os.path.join(tmp, "com.example.bigapp"))
            self.assertEqual(items[0]["location"], "libraryAppSupport")
            self.assertTrue(items[0]["name"].startswith("Application Support/"))
            self.assertIn("应用数据目录", items[0]["kind"])
            # 末级目录名可进入反向域名归因，不会被 Application Support/ 前缀干扰
            local_evidence.enrich_item(items[0], apps=[])
            attr = items[0].get("attributionHint") or {}
            self.assertEqual(attr.get("source"), "reverseDns")
            self.assertIn("bigapp", attr.get("owner") or "")
            only_big = deep_engine.scan_app_support(root=tmp, limit=5, min_bytes=2000)
            self.assertEqual([x["path"] for x in only_big], [os.path.join(tmp, "com.example.bigapp")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_container_scan_skips_uuid_and_attributes_group(self):
        import deep_engine
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            croot = os.path.join(tmp, "Containers")
            groot = os.path.join(tmp, "Group Containers")
            os.makedirs(croot)
            os.makedirs(groot)
            for name, size in [("com.example.CoolApp", 3000), ("com.example.tiny", 10),
                               ("08C5F440-5515-4720-9F82-EF83031C443C", 5000)]:
                d = os.path.join(croot, name)
                os.makedirs(d)
                with open(os.path.join(d, "data.db"), "wb") as fh:
                    fh.write(b"x" * size)
            for name, size in [("group.com.tencent.demo", 2500), ("5A4RE8SF68.com.example.small", 20)]:
                d = os.path.join(groot, name)
                os.makedirs(d)
                with open(os.path.join(d, "shared.db"), "wb") as fh:
                    fh.write(b"y" * size)
            citems = deep_engine.scan_library_containers(root=croot, limit=5, min_bytes=100)
            self.assertEqual(len(citems), 1)
            self.assertEqual(citems[0]["name"], "Containers/com.example.CoolApp")
            self.assertEqual(citems[0]["location"], "libraryContainers")
            self.assertIn("沙盒应用容器", citems[0]["kind"])
            local_evidence.enrich_item(citems[0], apps=[])
            self.assertEqual((citems[0].get("attributionHint") or {}).get("owner"), "「CoolApp」相关应用/游戏")
            gitems = deep_engine.scan_group_containers(root=groot, limit=5, min_bytes=100)
            self.assertEqual(len(gitems), 1)
            self.assertEqual(gitems[0]["location"], "libraryGroupContainers")
            self.assertIn("应用共享容器", gitems[0]["kind"])
            local_evidence.enrich_item(gitems[0], apps=[])
            self.assertIn("腾讯", (gitems[0].get("attributionHint") or {}).get("owner") or "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_library_extras_scan_and_savedstate_attribution(self):
        import deep_engine
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            p1 = os.path.join(tmp, "saved")
            p2 = os.path.join(tmp, "http")
            p3 = os.path.join(tmp, "logs")
            for d in (p1, p2, p3):
                os.makedirs(d)
            for base, name, size in [
                (p1, "com.tencent.xinWeChat.savedState", 3000),
                (p2, "com.apple.Safari", 2000),
                (p3, "SomeApp.logs", 500),
            ]:
                d = os.path.join(base, name)
                os.makedirs(d)
                with open(os.path.join(d, "f.bin"), "wb") as fh:
                    fh.write(b"z" * size)
            roots = [("Saved Application State", p1), ("HTTPStorages", p2), ("Logs", p3)]
            items = deep_engine.scan_library_extras(roots=roots, limit=5, min_bytes=100)
            self.assertEqual([x["sizeBytes"] for x in items], [3000, 2000, 500])
            self.assertEqual(items[0]["location"], "libraryExtras")
            self.assertTrue(items[0]["name"].startswith("Saved Application State/"))
            self.assertIn("窗口恢复状态", items[0]["kind"])
            local_evidence.enrich_item(items[0], apps=[])
            attr = items[0].get("attributionHint") or {}
            self.assertEqual(attr.get("source"), "reverseDns")
            self.assertIn("腾讯", attr.get("owner") or "")
            self.assertIn("xinWeChat", attr.get("owner") or "")
            diag = {"name": "Logs/DiagnosticReports", "path": os.path.join(p3, "DiagnosticReports")}
            local_evidence.enrich_item(diag, apps=[])
            self.assertIn("诊断报告", (diag.get("attributionHint") or {}).get("owner") or "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_preferences_scan_and_plist_attribution(self):
        import deep_engine
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            for name, size in [("com.tencent.xinWeChat.plist", 3000), ("com.apple.dock.plist", 2000),
                               ("tiny.plist", 50), ("notes.txt", 4000)]:
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(b"p" * size)
            items = deep_engine.scan_preferences(root=tmp, limit=2, min_bytes=100)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["path"], os.path.join(tmp, "com.tencent.xinWeChat.plist"))
            self.assertEqual(items[0]["location"], "libraryPreferences")
            self.assertEqual(items[0]["kind"], "偏好设置文件")
            self.assertTrue(items[0]["name"].startswith("Preferences/"))
            local_evidence.enrich_item(items[0], apps=[])
            attr = items[0].get("attributionHint") or {}
            self.assertEqual(attr.get("source"), "reverseDns")
            self.assertIn("腾讯", attr.get("owner") or "")
            self.assertNotIn("plist", (attr.get("owner") or "").lower())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_extra_dirs_and_settings(self):
        import deep_engine
        import store
        base = "/Users/Shared" if os.path.isdir("/Users/Shared") and os.access("/Users/Shared", os.W_OK) else None
        tmp = tempfile.mkdtemp(dir=base)
        old_max = deep_engine.EXTRA_SCAN_MAX_FILES
        try:
            d1 = os.path.join(tmp, "proj")
            os.makedirs(d1)
            with open(os.path.join(d1, "a.txt"), "w", encoding="utf-8") as fh:
                fh.write("hello")
            missing = os.path.join(tmp, "not-exist")
            link = os.path.join(tmp, "link")
            os.symlink(d1, link)
            skipped = []
            seen_progress = []
            items = deep_engine.scan_extra_dirs(
                [d1, missing, link, "relative/path"],
                progress=lambda done, total, path: seen_progress.append((done, total, path)),
                skipped=skipped,
            )
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["location"], "custom")
            self.assertEqual(items[0]["path"], d1)
            self.assertFalse(items[0]["sizeTruncated"])
            self.assertEqual(len(seen_progress), 1)
            self.assertEqual(len(skipped), 3)
            # 系统/临时目录自动跳过
            skipped2 = []
            sys_items = deep_engine.scan_extra_dirs(["/tmp", "/System", "/Volumes"], skipped=skipped2)
            self.assertEqual(sys_items, [])
            self.assertEqual(len(skipped2), 3)
            # 超过文件数上限时改为快速估算并标记 sizeTruncated
            deep_engine.EXTRA_SCAN_MAX_FILES = 2
            for i in range(5):
                with open(os.path.join(d1, "f%d.txt" % i), "w", encoding="utf-8") as fh:
                    fh.write("x" * 100)
            trunc = deep_engine.scan_extra_dirs([d1])
            self.assertEqual(len(trunc), 1)
            self.assertTrue(trunc[0]["sizeTruncated"])
            self.assertIn("快速估算", trunc[0]["whatItIs"])
            self.assertIn("includeLibraryCaches", store.DEFAULT_SETTINGS)
            self.assertTrue(store.DEFAULT_SETTINGS["includeLibraryCaches"])
            self.assertEqual(store.DEFAULT_SETTINGS["extraScanDirs"], [])
            self.assertIn("includeAppSupport", store.DEFAULT_SETTINGS)
            self.assertTrue(store.DEFAULT_SETTINGS["includeAppSupport"])
            self.assertIn("includeContainers", store.DEFAULT_SETTINGS)
            self.assertTrue(store.DEFAULT_SETTINGS["includeContainers"])
            self.assertIn("includeLibraryExtras", store.DEFAULT_SETTINGS)
            self.assertTrue(store.DEFAULT_SETTINGS["includeLibraryExtras"])
            self.assertIn("includePreferences", store.DEFAULT_SETTINGS)
            self.assertTrue(store.DEFAULT_SETTINGS["includePreferences"])
        finally:
            deep_engine.EXTRA_SCAN_MAX_FILES = old_max
            shutil.rmtree(tmp, ignore_errors=True)


class TestUpdater(unittest.TestCase):
    def test_version_compare(self):
        import updater
        self.assertTrue(updater.is_newer("0.6.0", "0.5.0"))
        self.assertTrue(updater.is_newer("v0.10.0", "0.9.9"))
        self.assertFalse(updater.is_newer("0.5.0", "0.5.0"))
        self.assertFalse(updater.is_newer("0.5.0", "0.6.0"))
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))

    def test_check_from_local_release_api(self):
        import updater
        payload = {
            "tag_name": "v0.6.0",
            "html_url": "https://github.com/baikaylyn/DeepCleanGent/releases/tag/v0.6.0",
            "published_at": "2026-12-17T12:00:00Z",
            "body": "更新说明",
            "assets": [{"name": "DeepCleanGent-0.6.0.dmg", "size": 123,
                        "browser_download_url": "https://example.com/a.dmg"}],
        }
        body = json.dumps(payload).encode("utf-8")

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), H)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = "http://127.0.0.1:%d/releases/latest" % srv.server_address[1]
            res = updater.check(force=True, current="0.5.0", url=url)
            self.assertTrue(res["ok"])
            self.assertTrue(res["hasUpdate"])
            self.assertEqual(res["latestVersion"], "0.6.0")
            self.assertEqual(res["assets"][0]["name"], "DeepCleanGent-0.6.0.dmg")
            same = updater.check(force=True, current="0.6.0", url=url)
            self.assertFalse(same["hasUpdate"])
        finally:
            srv.shutdown()
            srv.server_close()


class TestReport(unittest.TestCase):
    def test_report_groups_and_export(self):
        import report
        items = [
            {"name": "Application Support/OldApp", "path": "/x/OldApp", "sizeBytes": 2048,
             "kind": "应用数据目录", "locationTitle": "Library/Application Support 应用数据",
             "attributionHint": {"owner": "OldApp", "confidence": "high", "purpose": "旧应用数据",
                                 "basis": "反向域名 oldapp 匹配",
                                 "installStatus": {"state": "not_found", "note": "本机未找到同名软件"}}},
            {"name": "Application Support/RunningApp", "path": "/x/RunningApp", "sizeBytes": 1024,
             "attributionHint": {"owner": "RunningApp", "confidence": "high",
                                 "installStatus": {"state": "installed", "note": "本机已安装「RunningApp」"}}},
            {"name": "unknown", "path": "/x/unknown", "sizeBytes": 512},
        ]
        text = report.build_report(items, generated_at="2026-12-17 14:00:00")
        self.assertIn("条目总数：3", text)
        self.assertIn("可能残留（本机未找到已安装应用）：1", text)
        self.assertLess(text.index("## 可能残留"), text.index("## 本机已安装应用相关数据"))
        self.assertIn("### Application Support/OldApp", text)
        self.assertIn("关联软件状态：本机未找到同名软件", text)
        self.assertIn("| 名称 | 归属软件/项目 | 关联软件状态 | 大小 | 处置建议 |", text)
        self.assertIn("## 总览", text)
        self.assertIn("- 处置建议：", text)
        self.assertIn("- 判断依据：反向域名 oldapp 匹配", text)
        tmp = tempfile.mkdtemp()
        try:
            res = report.export(items, dest_dir=tmp)
            self.assertEqual(res["count"], 3)
            self.assertEqual(res["residueCount"], 1)
            self.assertTrue(os.path.exists(res["path"]))
            self.assertTrue(res["path"].endswith(".md"))
            self.assertTrue(res.get("htmlPath", "").endswith(".html"))
            self.assertTrue(os.path.exists(res["htmlPath"]))
            html_text = open(res["htmlPath"], encoding="utf-8").read()
            self.assertIn("<!doctype html>", html_text)
            self.assertIn("DeepCleanGent 只读分析报告", html_text)
            self.assertIn("OldApp", html_text)
            self.assertIn('data-filter="not_found"', html_text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_html_report_escapes_scripts(self):
        import report
        items = [{"name": "<script>alert(1)</script>", "path": "/x/<b>", "sizeBytes": 1,
                  "attributionHint": {"owner": "<img onerror=x>", "basis": "a & b",
                                      "installStatus": {"state": "not_found", "note": "<i>n</i>"}}}]
        html_text = report.build_html_report(items, generated_at="2026-12-17 14:00:00")
        self.assertNotIn("<script>alert(1)</script>", html_text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)
        self.assertNotIn("<img onerror=x>", html_text)
        self.assertIn("a &amp; b", html_text)

    def test_select_batch_items_scopes(self):
        import deep_analyze
        items = [
            {"name": "a", "knowledgeMatches": [{"id": "x"}],
             "attributionHint": {"owner": "A", "installStatus": {"state": "not_found"}}},
            {"name": "b", "knowledgeMatches": [],
             "attributionHint": {"owner": "B", "installStatus": {"state": "installed"}}},
            {"name": "c", "knowledgeMatches": [],
             "attributionHint": {"owner": "C", "installStatus": {"state": "not_found"}}},
            {"name": "d", "knowledgeMatches": []},
            {"name": "e", "knowledgeMatches": [{"id": "y"}],
             "attributionHint": {"owner": "E", "installStatus": {"state": "installed"}}},
        ]
        unmatched = [it["name"] for it in deep_analyze.select_batch_items(items, "unmatched")]
        self.assertEqual(unmatched, ["b", "c", "d"])
        uncertain = [it["name"] for it in deep_analyze.select_batch_items(items, "uncertain")]
        self.assertEqual(uncertain, ["a", "c", "d"])

    def test_report_empty_items_raises(self):
        import report
        with self.assertRaises(RuntimeError):
            report.export([])


class TestAnalysisCache(unittest.TestCase):
    def test_second_call_uses_cache_and_force_refreshes(self):
        import analysis_cache
        import deep_analyze
        import knowledge as knowledge_mod
        import model as model_mod
        from unittest import mock
        tmp = tempfile.mkdtemp()
        old_cache = analysis_cache.CACHE_PATH
        old_cand = None
        try:
            import candidates
            old_cand = candidates.CANDIDATES_PATH
            candidates.CANDIDATES_PATH = os.path.join(tmp, "candidates.json")
            analysis_cache.CACHE_PATH = os.path.join(tmp, "analysis-cache.json")
            item = {"name": "CacheProbe", "path": "/tmp/CacheProbe", "sizeBytes": 100, "mtime": 1,
                    "kind": "隐藏目录（占用）", "whatItIs": "未知"}
            settings = {"modelEnabled": True, "modelMode": "external",
                        "modelEndpoint": "http://127.0.0.1:9/v1/chat/completions", "modelName": "test-model"}
            fake = {"owner": "TestApp", "purpose": "测试", "whyLeft": "", "deleteImpact": "可删",
                    "confidence": "high", "basis": ["名称匹配"], "needsMoreEvidence": False}
            kb = knowledge_mod.KnowledgeBase()
            with mock.patch.object(model_mod, "analyze_item", return_value=fake) as m:
                r1 = deep_analyze.analyze(item, kb, settings)
                self.assertTrue(r1["modelUsed"])
                self.assertFalse(r1.get("cached", False))
                self.assertEqual(m.call_count, 1)
                r2 = deep_analyze.analyze(item, kb, settings)
                self.assertTrue(r2["modelUsed"])
                self.assertTrue(r2.get("cached"))
                self.assertEqual(m.call_count, 1)
                peek = deep_analyze.peek_cached(item, kb, settings)
                self.assertIsNotNone(peek)
                self.assertEqual(peek["model"]["owner"], "TestApp")
                r3 = deep_analyze.analyze(item, kb, settings, force=True)
                self.assertFalse(r3.get("cached", False))
                self.assertEqual(m.call_count, 2)
        finally:
            analysis_cache.CACHE_PATH = old_cache
            if old_cand is not None:
                import candidates
                candidates.CANDIDATES_PATH = old_cand
            shutil.rmtree(tmp, ignore_errors=True)


class TestMetadataAttribution(unittest.TestCase):
    def test_package_json_identifies_unknown_project(self):
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            proj = os.path.join(tmp, "workspace", "sky-notes")
            os.makedirs(proj)
            with open(os.path.join(proj, "package.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "SkyNotes", "description": "一款本地笔记工具",
                           "author": {"name": "demo"}}, fh, ensure_ascii=False)
            item = {"name": "sky-cache", "path": tmp}
            local_evidence.enrich_item(item, apps=[])
            joined = "\n".join(item["localHints"])
            self.assertIn("项目元数据", joined)
            self.assertIn("SkyNotes", joined)
            attr = item.get("attributionHint") or {}
            self.assertEqual(attr.get("owner"), "SkyNotes")
            self.assertEqual(attr.get("source"), "metadata")
            self.assertIn("SkyNotes", attr.get("purpose") or "")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_embedded_app_plist_wins_attribution(self):
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            app = os.path.join(tmp, "StarNote.app", "Contents")
            os.makedirs(app)
            import plistlib
            with open(os.path.join(app, "Info.plist"), "wb") as fh:
                plistlib.dump({"CFBundleDisplayName": "星记", "CFBundleIdentifier": "com.example.starnote",
                               "CFBundleShortVersionString": "1.2.3"}, fh)
            item = {"name": "random-cache", "path": tmp}
            local_evidence.enrich_item(item, apps=[])
            joined = "\n".join(item["localHints"])
            self.assertIn("应用元数据", joined)
            self.assertIn("星记", joined)
            self.assertIn("com.example.starnote", joined)
            attr = item.get("attributionHint") or {}
            self.assertEqual(attr.get("owner"), "星记")
            self.assertEqual(attr.get("source"), "metadata")
            self.assertEqual(attr.get("confidence"), "high")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_metadata_not_overridden_by_lower_evidence_knowledge(self):
        import local_evidence
        import deep_engine
        tmp = tempfile.mkdtemp()
        try:
            proj = os.path.join(tmp, "sky-cache")
            os.makedirs(proj)
            with open(os.path.join(proj, "package.json"), "w", encoding="utf-8") as fh:
                json.dump({"name": "SkyNotes"}, fh)
            item = {"name": "sky-cache", "path": proj, "kind": "缓存目录", "whatItIs": "test", "confidence": "low", "evidence": []}
            local_evidence.enrich_item(item, apps=[])
            self.assertEqual((item.get("attributionHint") or {}).get("source"), "metadata")
            deep_engine._apply_knowledge_attribution(item, [{
                "owner": "别的软件", "title": "别的软件", "confidence": "high",
                "purpose": "p", "matchReasons": ["pathContains"],
            }])
            self.assertEqual((item.get("attributionHint") or {}).get("source"), "metadata")
            self.assertEqual(item["attributionHint"]["owner"], "SkyNotes")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_toml_and_go_mod_metadata(self):
        import local_evidence
        tmp = tempfile.mkdtemp()
        try:
            py_root = os.path.join(tmp, "pyroot")
            py = os.path.join(py_root, "pytool")
            os.makedirs(py)
            with open(os.path.join(py, "pyproject.toml"), "w", encoding="utf-8") as fh:
                fh.write('[project]\nname = "PyTrace"\ndescription = "Python 跟踪工具"\n')
            py_item = {"name": "pytrace-cache", "path": py_root}
            local_evidence.enrich_item(py_item, apps=[])
            self.assertEqual((py_item.get("attributionHint") or {}).get("owner"), "PyTrace")
            go_root = os.path.join(tmp, "goroot")
            go = os.path.join(go_root, "goservice")
            os.makedirs(go)
            with open(os.path.join(go, "go.mod"), "w", encoding="utf-8") as fh:
                fh.write('module github.com/example/goservice\n\ngo 1.22\n')
            go_item = {"name": "goservice-cache", "path": go_root}
            local_evidence.enrich_item(go_item, apps=[])
            self.assertEqual((go_item.get("attributionHint") or {}).get("owner"), "github.com/example/goservice")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestRuntimeX64(unittest.TestCase):
    def test_runtime_plan_switches_to_x64_on_intel(self):
        import runtime
        from unittest import mock
        with mock.patch.object(runtime, "_arch", return_value="x86_64"):
            dest, urls, label, sha = runtime._runtime_plan()
        self.assertTrue(dest.endswith("llama-x64"))
        self.assertEqual(label, "x64")
        self.assertTrue(any("b13171" in u and "macos-x64" in u for u in urls))
        self.assertEqual(len(sha), 64)

    def test_download_runtime_extracts_x64_server_and_dylibs(self):
        import io
        import tarfile
        import runtime
        from unittest import mock
        tmp = tempfile.mkdtemp()
        old_runtime_dir = runtime.RUNTIME_DIR
        old_find = runtime.find_llama_server
        old_state = dict(runtime._state)
        old_cancel = runtime._cancel_event
        try:
            runtime.RUNTIME_DIR = os.path.join(tmp, "runtime")
            runtime._cancel_event = threading.Event()
            runtime.find_llama_server = lambda: None
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                for name, data in [("llama-x64/llama-server", b"#!/bin/sh\n"),
                                   ("llama-x64/libggml.1.2.0.dylib", b"libdata")]:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
                link = tarfile.TarInfo("llama-x64/libggml.1.dylib")
                link.type = tarfile.SYMTYPE
                link.linkname = "libggml.1.2.0.dylib"
                tf.addfile(link)
            payload = buf.getvalue()
            sha = hashlib.sha256(payload).hexdigest()
            dest_dir = os.path.join(runtime.RUNTIME_DIR, "llama-x64")

            def fake_download(url, target, timeout=30, cancel_event=None):
                with open(target, "wb") as fh:
                    fh.write(payload)

            with mock.patch.object(runtime, "_download", side_effect=fake_download), \
                    mock.patch.object(runtime, "_runtime_plan",
                                      return_value=(dest_dir, ["https://example.invalid/x64.tgz"], "x64", sha)):
                server = runtime._download_runtime()
            self.assertEqual(server, os.path.join(dest_dir, "llama-server"))
            self.assertTrue(os.path.isfile(server))
            self.assertTrue(os.path.islink(os.path.join(dest_dir, "libggml.1.dylib")))
            self.assertTrue(os.path.isfile(os.path.join(dest_dir, "libggml.1.2.0.dylib")))
        finally:
            runtime.RUNTIME_DIR = old_runtime_dir
            runtime.find_llama_server = old_find
            runtime._state.clear()
            runtime._state.update(old_state)
            runtime._cancel_event = old_cancel
            shutil.rmtree(tmp, ignore_errors=True)
