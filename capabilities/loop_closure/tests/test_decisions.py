"""Decision log: a later pass must not replace an earlier fail.

Exit 0 does not write a stage and does not make the log a credit ledger.
"""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("decisions", ROOT / "decisions.py")
decisions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(decisions)

SHA = "a" * 64


def row(result, unit="bot.worker::status-summary"):
    return f"2026-11-02T00:00:01Z\t{unit}\tkeep\told row stands\tdocs/reviews/x.md {SHA}\t{result}\n"


def parsed(previous, current):
    code, raw = decisions.assess_decisions(previous, current)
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
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_pass_result_is_not_a_stage(self):
        code, loaded = parsed(b"", row("pass").encode())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["row_count"], 1)
        self.assertFalse(loaded["credit_ledger"])
        self.assertNotIn("evidence_stage", loaded)

    def test_result_outside_pass_fail_hold_is_input_error(self):
        code, loaded = parsed(b"", row("PASS").encode())
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertFalse(loaded["credit_ledger"])

    def test_evidence_without_a_sha_is_input_error(self):
        text = row("hold").replace(f"docs/reviews/x.md {SHA}", "docs/reviews/x.md")
        code, loaded = parsed(b"", text.encode())
        self.assertEqual(code, 5)
        self.assertIn("evidence", loaded["reason"])


if __name__ == "__main__":
    unittest.main()
