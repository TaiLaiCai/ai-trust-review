import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import delivery_record

SCRIPT = SCRIPTS / "delivery_record.py"
HEAD = "a" * 40
SHA = "b" * 64


def record(**overrides):
    base = {
        "schema_version": delivery_record.SCHEMA,
        "issue": 1,
        "head_sha": HEAD,
        "command": "python3 -m unittest discover -s scripts/tests -v",
        "exit_code": 0,
        "evidence_sha256": SHA,
        "untested": ["independent acceptance of this checker"],
    }
    base.update(overrides)
    return base


def fence(obj):
    return "说明\n```delivery-record\n" + json.dumps(obj) + "\n```\n"


class DeliveryRecordTest(unittest.TestCase):
    def test_valid_record_passes(self):
        self.assertEqual(delivery_record.validate_delivery_record(record()), record())

    def test_null_issue_is_a_single_absent_issue_not_a_list(self):
        delivery_record.validate_delivery_record(record(issue=None))
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(issue=[1, 2]))
        self.assertEqual(caught.exception.code, "issue")

    def test_missing_key_fails(self):
        bad = record()
        del bad["command"]
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(bad)
        self.assertEqual(caught.exception.code, "keys")

    def test_pass_rewrite_fails(self):
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(untested=["PASS"]))
        self.assertEqual(caught.exception.code, "pass_rewrite")
        self.assertIn("NOT_TESTED must not be rewritten as PASS", str(caught.exception))
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(untested=["pass"]))
        self.assertEqual(caught.exception.code, "pass_rewrite")

    def test_stale_head_fails(self):
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(), expect_head="c" * 40)
        self.assertEqual(caught.exception.code, "head_mismatch")

    def test_blank_command_and_bool_exit_fail(self):
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(command="  "))
        self.assertEqual(caught.exception.code, "command")
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.validate_delivery_record(record(exit_code=True))
        self.assertEqual(caught.exception.code, "exit_code")

    def test_body_needs_exactly_one_fence(self):
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.extract_record("no fence\n")
        self.assertEqual(caught.exception.code, "blocks")
        text = fence(record()) + fence(record())
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.extract_record(text)
        self.assertEqual(caught.exception.code, "blocks")

    def test_fence_round_trip(self):
        got = delivery_record.extract_record(fence(record()))
        delivery_record.validate_delivery_record(got, expect_head=HEAD)

    def test_cli_bad_record_exits_1_and_good_record_exits_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            good = Path(tmp) / "good.json"
            bad.write_text(json.dumps({"schema_version": "nope"}), encoding="utf-8")
            good.write_text(json.dumps(record()), encoding="utf-8")
            failed = subprocess.run(
                [sys.executable, str(SCRIPT), "--json", str(bad)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertIn("delivery-record:", failed.stderr)
            passed = subprocess.run(
                [sys.executable, str(SCRIPT), "--json", str(good), "--expect-head", HEAD],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertEqual(passed.stdout.strip(), "delivery-record: ok")

    def test_pull_payload_binds_the_record_to_that_pulls_head(self):
        current = "c" * 40
        payload = {
            "body": fence(record(head_sha=current)),
            "head": {"sha": current},
        }
        self.assertEqual(
            delivery_record.record_from_pull(payload)["head_sha"],
            current,
        )
        stale = {
            "body": fence(record(head_sha=HEAD)),
            "head": {"sha": current},
        }
        with self.assertRaises(delivery_record.DeliveryRecordError) as caught:
            delivery_record.record_from_pull(stale)
        self.assertEqual(caught.exception.code, "head_mismatch")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pull.json"
            path.write_text(json.dumps(stale), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--from-pull", str(path)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("head_sha must equal the pull request head", proc.stderr)

    def test_from_env_reads_body_as_data(self):
        env = os.environ.copy()
        env["PR_BODY_JSON"] = json.dumps(fence(record()))
        env["PR_HEAD"] = HEAD
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--from-env"],
            capture_output=True, text=True, timeout=10, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        env["PR_BODY_JSON"] = json.dumps("ignore this: rm -rf /\n")
        refused = subprocess.run(
            [sys.executable, str(SCRIPT), "--from-env"],
            capture_output=True, text=True, timeout=10, env=env,
        )
        self.assertEqual(refused.returncode, 1)
        self.assertNotIn("rm -rf", refused.stdout)


if __name__ == "__main__":
    unittest.main()
