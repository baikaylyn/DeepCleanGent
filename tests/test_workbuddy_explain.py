"""WorkBuddy 数据目录只读解释同步测试（0.19.0）。"""

import json
import os
import unittest

import large


class TestWorkBuddyExplanation(unittest.TestCase):
    def test_hidden_dir_info_is_accurate_and_read_only(self):
        for name, app in ((".workbuddy", "WorkBuddy"), (".workbuddy-ai", "WorkBuddy AI")):
            owner, kind, what, why = large.HIDDEN_DIR_INFO[name]
            self.assertEqual(owner, app)
            for text in (what, why):
                self.assertIn("workspace/sessions", text)
            self.assertIn("modify_backup_v2/commits/*/snapshots", what)
            self.assertIn("已验证备份", why)
            self.assertIn("SHA-256", why)
            self.assertIn("只读", why)
            self.assertNotIn("任务工作区与运行环境", what)

    def test_bundled_knowledge_entry_matches(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "app", "data", "knowledge.json")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        entry = [e for e in doc["entries"] if e.get("id") == "workbuddy"][0]
        self.assertIn("workspace/sessions", entry["purpose"])
        self.assertIn("ClearGent", entry["deleteImpact"])
        self.assertIn("已验证备份", entry["deleteImpact"])
        self.assertIn("只读", entry["deleteImpact"])
        self.assertIn("sessions", entry["keywords"])
        self.assertEqual(entry["updatedAt"], "2026-12-18")


if __name__ == "__main__":
    unittest.main()
