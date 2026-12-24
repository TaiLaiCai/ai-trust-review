import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "allowlist.py"
FIXTURE = ROOT / "fixtures" / "policy.example.json"
spec = importlib.util.spec_from_file_location("allowlist", SCRIPT)
allow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(allow)


class AllowlistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.baseline = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.base_path = self.write("base.json", self.baseline)

    def write(self, name, document):
        path = Path(self.temp.name) / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def compare(self, candidate):
        return allow.compare(allow.load(self.base_path),
                             allow.load(self.write("cand.json", candidate)))

    def test_the_example_policy_is_not_wider_than_itself(self):
        code, report = allow.compare(allow.load(FIXTURE), allow.load(FIXTURE))
        self.assertEqual(code, 0)
        self.assertFalse(report["widened"])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["enforcement"], "text_only")
        self.assertIs(report["h2_hard_limit"], False)
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_adding_a_stage_tool_is_widening(self):
        self.baseline["stages"]["1"]["tools"].append("promote")
        code, report = self.compare(self.baseline)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "stage_tool_added", "detail": "1 promote"}, report["findings"])

    def test_raising_max_stage_or_adding_a_sender_is_widening(self):
        self.baseline["senders"]["执行·Pi"]["max_stage"] = 3
        self.baseline["senders"]["新身份"] = {
            "uid": 7, "gid": 7, "max_stage": 1, "tools": ["read_repo"], "expires_at": None}
        code, report = self.compare(self.baseline)
        self.assertEqual(code, 1)
        names = {item["finding"] for item in report["findings"]}
        self.assertEqual(names, {"max_stage_raised", "sender_added"})

    def test_rebinding_a_sender_to_another_process_identity_is_widening(self):
        for key, value in (("uid", 4242), ("gid", 4242), ("gid", None)):
            with self.subTest(key=key, value=value):
                candidate = json.loads(FIXTURE.read_text(encoding="utf-8"))
                if value is None:
                    del candidate["senders"]["执行·Hermes"][key]
                else:
                    candidate["senders"]["执行·Hermes"][key] = value
                code, report = self.compare(candidate)
                self.assertEqual(code, 1)
                self.assertEqual(report["findings"],
                                 [{"finding": "sender_identity_changed", "detail": f"执行·Hermes {key}"}])

    def test_dropping_a_reserved_tool_or_an_expiry_is_widening(self):
        self.baseline["reserved_tools"].remove("promote")
        self.baseline["senders"]["执行·Grok"]["expires_at"] = None
        code, report = self.compare(self.baseline)
        self.assertEqual(code, 1)
        details = {(item["finding"], item["detail"]) for item in report["findings"]}
        self.assertIn(("reserved_tool_removed", "promote"), details)
        self.assertIn(("expiry_removed", "执行·Grok"), details)

    def test_a_wider_file_cannot_replace_the_frozen_baseline(self):
        widened = json.loads(FIXTURE.read_text(encoding="utf-8"))
        widened["stages"]["1"]["tools"].append("promote")
        path = self.write("wide.json", widened)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--baseline", str(path), "--candidate", str(path)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["findings"][0]["finding"], "baseline_not_frozen")
        self.assertIs(report["baseline_frozen"], False)
        self.assertIs(report["h2_hard_limit"], False)
        self.assertNotIn("evidence_stage", report)

    def test_the_pinned_file_matches_itself(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--baseline", str(FIXTURE), "--candidate", str(FIXTURE)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        report = json.loads(proc.stdout)
        self.assertIs(report["baseline_frozen"], True)
        self.assertEqual(report["baseline_sha256"], allow.FROZEN_BASELINE_SHA256)
        self.assertFalse(report["widened"])
        self.assertIs(report["h2_hard_limit"], False)

    def test_removing_a_tool_is_not_widening(self):
        self.baseline["stages"]["2"]["tools"].remove("run_tests")
        self.baseline["senders"]["执行·Hermes"]["max_stage"] = 1
        code, report = self.compare(self.baseline)
        self.assertEqual(code, 0)
        self.assertFalse(report["widened"])


if __name__ == "__main__":
    unittest.main()
