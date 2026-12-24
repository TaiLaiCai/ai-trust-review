"""A ruleset document is read, not written.

The frozen six checks are the names in the 2026-11-12 and 2026-12-09
readbacks. review-independence stays outside that freeze. A matching strict
ruleset with one approving review does not grant a stage.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ruleset_readback", HERE / "ruleset_readback.py")
readback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(readback)

WORKFLOW_CHECKS = frozenset(readback.FROZEN_CONTEXTS) | {"review-independence"}


def document(contexts=None, strict=True, count=1, enforcement="active", extra_rule=None):
    rules = [
        {
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": strict,
                "required_status_checks": [
                    {"context": name}
                    for name in (contexts if contexts is not None else readback.FROZEN_CONTEXTS)
                ],
            },
        },
        {
            "type": "pull_request",
            "parameters": {"required_approving_review_count": count},
        },
    ]
    if extra_rule is not None:
        rules.append(extra_rule)
    return json.dumps({
        "id": 26351164,
        "enforcement": enforcement,
        "rules": rules,
        "updated_at": "2026-11-29T13:18:00.370Z",
    }).encode()


class RulesetReadback(unittest.TestCase):
    def test_the_freeze_is_the_workflow_jobs_without_review_independence(self):
        self.assertEqual(
            set(readback.FROZEN_CONTEXTS) | {"review-independence"},
            WORKFLOW_CHECKS,
        )
        self.assertNotIn("review-independence", readback.FROZEN_CONTEXTS)
        self.assertEqual(len(readback.FROZEN_CONTEXTS), 6)

    def test_a_strict_ruleset_with_one_review_does_not_grant_a_stage(self):
        code, report = readback.assess(document())
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["ruleset_not_observed"])
        self.assertEqual(report["ruleset_observed"], "NOT_TESTED")
        self.assertEqual(report["review_independence_in_ruleset"], False)
        self.assertEqual(report["required_approving_review_count"], 1)
        self.assertEqual(report["ruleset_written"], False)
        self.assertEqual(report["stage_granted"], False)
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_the_live_shape_is_not_strict_and_requires_no_approving_review(self):
        code, report = readback.assess(document(strict=False, count=0))
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], [
            "checks_not_required_on_latest_head",
            "approving_review_not_required",
            "ruleset_not_observed",
        ])
        self.assertEqual(report["observed_contexts"], list(readback.FROZEN_CONTEXTS))
        self.assertEqual(report["review_independence_in_ruleset"], False)
        self.assertEqual(report["ruleset_written"], False)
        self.assertEqual(report["stage_granted"], False)

    def test_a_changed_context_list_is_drift(self):
        contexts = list(readback.FROZEN_CONTEXTS) + ["review-independence"]
        code, report = readback.assess(document(contexts=contexts))
        self.assertEqual(code, 1)
        self.assertIn("ruleset_drift", report["findings"])
        self.assertEqual(report["review_independence_in_ruleset"], True)
        self.assertEqual(report["stage_granted"], False)

    def test_the_payload_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            contexts = list(readback.FROZEN_CONTEXTS[:-1]) + [f"$(touch {marker})"]
            code, _ = readback.assess(document(contexts=contexts, strict=False, count=0))
            self.assertEqual(code, 1)
            self.assertFalse(marker.exists())

    def test_the_live_shape_exits_one_from_the_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ruleset.json"
            path.write_bytes(document(strict=False, count=0))
            proc = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(path)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["ruleset_id"], 26351164)
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertEqual(report["ruleset_written"], False)
        self.assertEqual(report["ruleset_observed"], "NOT_TESTED")

    def test_a_symlink_or_unreadable_document_exits_five(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "ruleset.json"
            target.write_bytes(document())
            link = root / "link.json"
            os.symlink(target, link)
            linked = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(link)],
                capture_output=True, text=True, timeout=10,
            )
            missing = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(root / "absent.json")],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(linked.returncode, 5)
        self.assertEqual(json.loads(linked.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(json.loads(linked.stdout)["ruleset_written"], False)
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(json.loads(missing.stdout)["s2_judgment"], "NOT_TESTED")

    def test_a_deeply_nested_document_is_input_error(self):
        raw = ("[" * 100000 + "1" + "]" * 100000).encode()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deep.json"
            path.write_bytes(raw)
            proc = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(path)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(proc.returncode, 5)
        report = json.loads(proc.stdout)
        self.assertEqual(report["result"], "INPUT_ERROR")
        self.assertEqual(report["reason"], "ruleset is nested too deeply")
        self.assertEqual(report["ruleset_written"], False)
        self.assertEqual(proc.stderr, "")

    def test_a_parent_symlink_still_reads_the_regular_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            target = real / "ruleset.json"
            target.write_bytes(document())
            parent = root / "parent"
            os.symlink(real, parent)
            proc = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(parent / "ruleset.json")],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["findings"], ["ruleset_not_observed"])
        self.assertEqual(report["ruleset_observed"], "NOT_TESTED")

    def test_duplicate_keys_and_a_nul_path_exit_five(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dup.json"
            path.write_text('{"id":26351164,"id":1,"enforcement":"active","rules":[]}', encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(HERE / "ruleset_readback.py"), str(path)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(proc.returncode, 5)
        self.assertEqual(json.loads(proc.stdout)["reason"], "duplicate JSON key")
        with self.assertRaises(readback.InputError):
            readback._read("foo\x00.json")


if __name__ == "__main__":
    unittest.main()
