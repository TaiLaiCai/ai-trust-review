import copy
import json
from pathlib import Path
import unittest

from capabilities.receipt_chain.check import reconcile


def check(rows):
    return reconcile("case-1", "a"*40, rows)


class TestChain(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(task="case-1", head="a"*40, stage=s, sha256=str(i)*64)
                     for i, s in enumerate(("authorization", "dispatch", "processed", "outcome"))]

    def test_complete_without_replay(self):
        report = check(self.rows)
        self.assertEqual(report["state"], "CONSISTENT")
        self.assertEqual(report["duplicates"], [])
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["independent_verification"], "NOT_TESTED")

    def test_authorization_cannot_double_as_outcome(self):
        self.rows[-1]["sha256"] = self.rows[0]["sha256"]
        report = check(self.rows)
        self.assertEqual(report["state"], "CONFLICT")
        self.assertEqual(report["independent_verification"], "NOT_TESTED")
        self.assertEqual(report["conflicts"], [(3, "reused_evidence")])
        self.assertEqual(report["missing"], ["outcome"])

    def test_every_prefix(self):
        for i in range(4):
            result = check(self.rows[:i])
            self.assertEqual(result["state"], "NOT_TESTED")
            self.assertEqual(result["independent_verification"], "NOT_TESTED")
            self.assertEqual(result["missing"], [r["stage"] for r in self.rows[i:]])

    def test_replay_after_terminal(self):
        rows = self.rows * 2
        before = copy.deepcopy(rows)
        report = check(rows)
        self.assertEqual(rows, before)
        self.assertEqual(report["duplicates"], [4, 5, 6, 7])
        self.assertEqual(report["state"], "CONSISTENT")
        self.assertEqual(report["independent_verification"], "NOT_TESTED")

    def test_conflict_cannot_be_cleared_by_replay(self):
        first = self.rows[1]
        result = check(self.rows + [dict(first, sha256="b"*64), first])
        self.assertEqual(result["state"], "CONFLICT")
        self.assertEqual(result["first"]["dispatch"], first["sha256"])
        self.assertEqual(result["independent_verification"], "NOT_TESTED")
        self.assertEqual(result["conflicts"], [(4, "digest")])

    def test_identity_checked_before_deduplication(self):
        for patch in (dict(task="other"), dict(head="f"*40)):
            result = check(self.rows + [dict(self.rows[1], **patch)])
            self.assertEqual(result["state"], "CONFLICT")
            self.assertEqual(result["independent_verification"], "NOT_TESTED")
            self.assertEqual(result["conflicts"], [(4, "identity")])
            self.assertFalse(result["duplicates"])

    def test_no_authorization_record(self):
        report = check(self.rows[1:] + self.rows)
        self.assertEqual(report["state"], "CONFLICT")
        self.assertEqual(report["independent_verification"], "NOT_TESTED")
        self.assertEqual(report["conflicts"][0], (0, "order"))

    def test_processed_cannot_double_as_outcome(self):
        self.rows[-1]["sha256"] = self.rows[-2]["sha256"]
        report = check(self.rows)
        self.assertEqual(report["state"], "CONFLICT")
        self.assertEqual(report["independent_verification"], "NOT_TESTED")
        self.assertEqual(report["conflicts"], [(3, "reused_evidence")])
        self.assertEqual(report["missing"], ["outcome"])

    def test_invalid(self):
        for patch in (dict(stage="uploaded"), dict(sha256=""), dict(command="ignored"),
                      dict(stage=[]), dict(task=True), dict(head="a"*39)):
            with self.assertRaises(ValueError):
                check([dict(self.rows[0], **patch)])
        with self.assertRaises(ValueError):
            check(self.rows * 257)
        with self.assertRaises(ValueError):
            reconcile("", "a"*40, [])

    def test_feature_map_matches_suite(self):
        path = Path(__file__).resolve().parents[1] / "feature-map.json"
        mapping = json.loads(path.read_text(encoding="utf-8"))
        listed = [name for step in mapping["steps"] for name in step["tests"]]
        discovered = unittest.defaultTestLoader.getTestCaseNames(TestChain)
        self.assertCountEqual(listed, discovered)
