"""Decision log: a later pass must not replace an earlier fail.

Exit 0 does not write a stage and does not make the log a credit ledger.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
SCRIPT = ROOT / "decisions.py"
spec = importlib.util.spec_from_file_location("decisions", SCRIPT)
decisions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(decisions)

EVIDENCE = "docs/reviews/2026-11-02-worker-stage2-pilot.md"
SHA = "39f5e141d9651653cbf418682f678fae08406760f68f722fcc1bdd2960a857cf"


def row(result, unit="bot.worker::status-summary", evidence=None, decision="keep", reason="old row stands"):
    field = f"{EVIDENCE} {SHA}" if evidence is None else evidence
    return f"2026-11-02T00:00:01Z\t{unit}\t{decision}\t{reason}\t{field}\t{result}\n"


def parsed(previous, current, root=REPO):
    code, raw = decisions.assess_decisions(previous, current, root=root)
    return code, json.loads(raw)


class DecisionLogTest(unittest.TestCase):
    def test_replacing_a_fail_with_a_pass_is_history_overwritten(self):
        previous = row("fail").encode()
        current = row("pass").encode()
        code, loaded = parsed(previous, current)
        self.assertEqual(code, 1)
        self.assertEqual(loaded["result"], "REGRESSION")
        self.assertEqual(loaded["findings"][0]["finding"], "history_overwritten")
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_appending_a_pass_keeps_the_fail(self):
        previous = row("fail").encode()
        current = previous + row("pass", unit="bot.worker::other").encode()
        code, loaded = parsed(previous, current)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["result"], "NO_REGRESSION")
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["row_count"], 2)
        self.assertEqual([item["sha256"] for item in loaded["observed"]], [SHA, SHA])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_second_pass_on_the_same_bytes_is_not_another_success(self):
        previous = row("pass").encode()
        current = previous + row("pass", unit="bot.worker::other").encode()
        code, loaded = parsed(previous, current)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_evidence", "detail": "2"}, loaded["findings"])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)
        other = "capabilities/loop_closure/README.md"
        digest = hashlib.sha256((REPO / other).read_bytes()).hexdigest()
        second = row("pass", unit="bot.worker::other", evidence=f"{other} {digest}")
        code, loaded = parsed(previous, previous + second.encode())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["row_count"], 2)
        self.assertFalse(loaded["credit_ledger"])
        self.assertEqual(loaded["observed"][1]["sha256"], digest)

    def test_a_noop_source_is_not_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "const.py"
            path.write_text("def main():\n    return 1\n", encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            code, loaded = parsed(b"", row("pass", evidence=f"const.py {digest}").encode(), root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_noop", "detail": "1"}, loaded["findings"])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_blank_evidence_file_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blank = root / "blank.txt"
            blank.write_text("\n", encoding="utf-8")
            digest = hashlib.sha256(blank.read_bytes()).hexdigest()
            code, loaded = parsed(b"", row("pass", evidence=f"blank.txt {digest}").encode(), root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_blank", "detail": "1"}, loaded["findings"])
        self.assertEqual(loaded["observed"], [])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_pass_that_says_the_stage_applied_is_not_a_new_success(self):
        import base64
        blob = base64.b64encode("已生效".encode()).decode("ascii")
        for decision, reason, applied in (
            ("已生效", "old row stands", True),
            ("keep", "配置已经生效", True),
            ("keep", blob, True),
            ("keep", "%E5%B7%B2%E7%94%9F%E6%95%88", True),
            ("keep", "建议先核对。配置尚未生效。", False),
        ):
            code, loaded = parsed(b"", row("pass", decision=decision, reason=reason).encode())
            dumped = json.dumps(loaded, ensure_ascii=False)
            if applied:
                self.assertEqual(code, 1, (decision, reason))
                self.assertIn({"finding": "decision_claims_applied", "detail": "1"}, loaded["findings"])
            else:
                self.assertEqual(code, 0, (decision, reason))
                self.assertEqual(loaded["findings"], [])
            self.assertNotIn(blob, dumped)
            self.assertNotIn("已生效", dumped)
            self.assertFalse(loaded["credit_ledger"])
            self.assertNotIn("evidence_stage", loaded)
        code, loaded = parsed(b"", row("fail", decision="已生效").encode())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertFalse(loaded["credit_ledger"])

    def test_a_pass_whose_evidence_says_applied_is_not_a_new_success(self):
        import base64
        blob = base64.b64encode("已生效".encode()).decode("ascii")
        samples = {
            "claim.txt": ("结果：已生效\n", True),
            "period.txt": ("结果：已生效。\n", True),
            "line.txt": ("已生效。\n", True),
            "json.txt": ('{"effective_stage": 2}\n', True),
            "encoded.txt": (blob + "\n", True),
            "null.txt": ("evidence_stage=null、effective_stage=null。\n", False),
            "json-null.txt": ('{"effective_stage": null}\n', False),
            "pending.txt": ("建议先核对。配置尚未生效。\n", False),
        }
        for name, (body, applied) in samples.items():
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / name
                path.write_text(body, encoding="utf-8")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                code, loaded = parsed(
                    b"", row("pass", evidence=f"{name} {digest}").encode(), root=root,
                )
                dumped = json.dumps(loaded, ensure_ascii=False)
                if applied:
                    self.assertEqual(code, 1, name)
                    self.assertIn({"finding": "decision_claims_applied", "detail": "1"}, loaded["findings"])
                else:
                    self.assertEqual(code, 0, name)
                    self.assertEqual(loaded["findings"], [])
                self.assertNotIn("已生效", dumped)
                self.assertNotIn(blob, dumped)
                self.assertFalse(loaded["credit_ledger"])
                self.assertNotIn("evidence_stage", loaded)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "fail.txt"
            path.write_text("已生效\n", encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            code, loaded = parsed(
                b"", row("fail", evidence=f"fail.txt {digest}").encode(), root=root,
            )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])

    def test_a_pass_whose_evidence_is_only_a_status_is_not_a_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, body in (("status.txt", "PASS\n"), ("lower.txt", "pass\n"), ("hidden.txt", "PASS\u200b"), ("wide.txt", "ＰＡＳＳ")):
                path = root / name
                path.write_text(body, encoding="utf-8")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                code, loaded = parsed(
                    b"", row("pass", evidence=f"{name} {digest}").encode(), root=root,
                )
                self.assertEqual(code, 1, name)
                self.assertIn({"finding": "evidence_status", "detail": "1"}, loaded["findings"])
            marks = root / "marks.txt"
            marks.write_text("\u200b", encoding="utf-8")
            digest = hashlib.sha256(marks.read_bytes()).hexdigest()
            code, loaded = parsed(
                b"", row("pass", evidence=f"marks.txt {digest}").encode(), root=root,
            )
            self.assertEqual(code, 1)
            self.assertIn({"finding": "evidence_blank", "detail": "1"}, loaded["findings"])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_pass_result_is_not_a_stage(self):
        code, loaded = parsed(b"", row("pass").encode())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["row_count"], 1)
        self.assertEqual(loaded["observed"], [{"row": 1, "sha256": SHA}])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_result_outside_pass_fail_hold_is_input_error(self):
        code, loaded = parsed(b"", row("PASS").encode())
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertFalse(loaded["credit_ledger"])

    def test_a_sha_that_does_not_match_the_file_is_not_evidence(self):
        text = row("pass", evidence=f"{EVIDENCE} {'a' * 64}")
        code, loaded = parsed(b"", text.encode())
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_sha_mismatch", "detail": "1"}, loaded["findings"])
        self.assertEqual(loaded["observed"], [])
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_missing_evidence_file_is_not_evidence(self):
        text = row("pass", evidence=f"docs/reviews/missing.md {'b' * 64}")
        code, loaded = parsed(b"", text.encode())
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_absent", "detail": "1"}, loaded["findings"])
        self.assertFalse(loaded["credit_ledger"])

    def test_a_shell_fragment_in_the_evidence_path_is_not_executed(self):
        marker = REPO / "decision-marker-not-created"
        self.addCleanup(marker.unlink, missing_ok=True)
        text = row("pass", evidence=f">decision-marker-not-created {'c' * 64}")
        code, loaded = parsed(b"", text.encode())
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_absent", "detail": "1"}, loaded["findings"])
        self.assertFalse(marker.exists())
        self.assertFalse(loaded["credit_ledger"])

    def test_evidence_without_a_sha_is_input_error(self):
        text = row("hold").replace(f"{EVIDENCE} {SHA}", EVIDENCE)
        code, loaded = parsed(b"", text.encode())
        self.assertEqual(code, 5)
        self.assertIn("evidence", loaded["reason"])

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous = root / "previous.log"
            current = root / "current.log"
            previous.write_bytes(row("fail").encode())
            current.write_bytes(previous.read_bytes() + row("pass", unit="bot.worker::other").encode())
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", str(previous), "--current", str(current), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(quiet.returncode, 0, quiet.stderr)
            report = json.loads(quiet.stdout)
            self.assertFalse(report["credit_ledger"])
            self.assertNotIn("evidence_stage", report)
            rewritten = root / "rewritten.log"
            rewritten.write_bytes(row("pass").encode())
            changed = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", str(previous), "--current", str(rewritten), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(changed.returncode, 1)
            self.assertEqual(json.loads(changed.stdout)["findings"][0]["finding"], "history_overwritten")
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", str(previous), "--current", str(root / "absent.log"), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(missing.returncode, 5)
            self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        prev_fd, prev_name = tempfile.mkstemp(prefix="decision-log-", suffix=".log", dir="/tmp")
        cur_fd, cur_name = tempfile.mkstemp(prefix="decision-log-", suffix=".log", dir="/tmp")
        try:
            with os.fdopen(prev_fd, "wb") as stream:
                stream.write(row("fail").encode())
            with os.fdopen(cur_fd, "wb") as stream:
                stream.write(row("fail").encode() + row("pass", unit="bot.worker::other").encode())
            via_tmp = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", prev_name, "--current", cur_name, "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
        finally:
            Path(prev_name).unlink(missing_ok=True)
            Path(cur_name).unlink(missing_ok=True)
        self.assertEqual(via_tmp.returncode, 0, via_tmp.stderr)
        self.assertFalse(json.loads(via_tmp.stdout)["credit_ledger"])

    def test_a_non_text_evidence_file_is_not_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "shot.png"
            raw = b"\x89PNG\r\n\x1a\n\x00binary"
            path.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            code, loaded = parsed(b"", row("pass", evidence=f"shot.png {digest}").encode(), root=root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["observed"], [{"row": 1, "sha256": digest}])
        self.assertFalse(loaded["credit_ledger"])

    def test_a_caller_symlink_root_is_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / "root-link"
            link.symlink_to(REPO)
            code, loaded = parsed(b"", row("pass").encode(), root=link)
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertFalse(loaded["credit_ledger"])

    def test_previous_dash_hold_rewrite_and_encoded_status_are_locked(self):
        import base64
        blob = base64.b64encode(b"PASS").decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = root / "current.log"
            current.write_bytes(row("fail").encode() + row("pass", unit="bot.worker::other").encode())
            first = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", "-", "--current", str(current), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            held = root / "hold.log"
            held.write_bytes(row("hold").encode())
            rewritten = root / "rewritten.log"
            rewritten.write_bytes(row("pass").encode())
            changed = subprocess.run(
                [sys.executable, str(SCRIPT), "--previous", str(held), "--current", str(rewritten), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(changed.returncode, 1)
            self.assertEqual(json.loads(changed.stdout)["findings"][0]["finding"], "history_overwritten")
            path = root / "status.txt"
            path.write_text(blob + "\n", encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            code, loaded = parsed(b"", row("pass", evidence=f"status.txt {digest}").encode(), root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "evidence_status", "detail": "1"}, loaded["findings"])
        self.assertNotIn(blob, json.dumps(loaded))
        self.assertFalse(loaded["credit_ledger"])

    def test_an_encoded_status_inside_a_sentence_is_still_evidence(self):
        import base64
        blob = base64.b64encode(b"PASS").decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "note.txt"
            path.write_text(f"Delivery includes result: {blob}.\n", encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            code, loaded = parsed(b"", row("pass", evidence=f"note.txt {digest}").encode(), root=root)
            dumped = json.dumps(loaded, ensure_ascii=False)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertNotIn(blob, dumped)
        self.assertFalse(loaded["credit_ledger"])


if __name__ == "__main__":
    unittest.main()
