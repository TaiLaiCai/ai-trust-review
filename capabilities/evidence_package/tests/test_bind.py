import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "bind.py"
spec = importlib.util.spec_from_file_location("bind", SCRIPT)
bind = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bind)


def git(repo, *args, check=True):
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return proc


class SameArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        self.payload = b"actual output\n"
        (self.repo / "result.txt").write_bytes(self.payload)
        git(self.repo, "add", "result.txt")
        git(self.repo, "commit", "-m", "one")
        self.commit = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.manifest = Path(self.temp.name) / "manifest.json"
        self.entry_sha = hashlib.sha256(self.payload).hexdigest()
        self.write_manifest([{"path": "result.txt", "sha256": self.entry_sha}])

    def write_manifest(self, entries):
        self.manifest.write_bytes(json.dumps({
            "schema_version": "evidence-package/v1", "artifacts": entries,
        }, separators=(",", ":")).encode())

    def assess(self, **over):
        args = {"repo": self.repo, "commit": self.commit, "ci_head": self.commit,
                "manifest_path": self.manifest}
        args.update(over)
        return bind.assess(**args)

    def test_commit_blob_matches_after_worktree_changes(self):
        (self.repo / "result.txt").write_bytes(b"worktree was edited\n")
        code, report = self.assess()
        self.assertEqual(code, 0)
        self.assertTrue(report["same_bytes"])
        self.assertEqual(report["message_binding"], "NOT_TESTED")
        self.assertEqual(report["ci_run_binding"], "NOT_TESTED")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)
        self.assertFalse(report["executed_manifest_commands"])

    def test_manifest_bytes_are_not_executed(self):
        marker = Path(self.temp.name) / "marker"
        payload = b"$(touch " + str(marker).encode() + b")\n"
        (self.repo / "result.txt").write_bytes(payload)
        git(self.repo, "add", "result.txt")
        git(self.repo, "commit", "-m", "inert")
        commit = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.write_manifest([{"path": "result.txt", "sha256": hashlib.sha256(payload).hexdigest()}])
        code, report = self.assess(commit=commit, ci_head=commit)
        self.assertEqual(code, 0, report)
        self.assertFalse(marker.exists())
        self.assertNotIn(str(marker), json.dumps(report))

    def test_wrong_manifest_digest_is_a_mismatch(self):
        self.write_manifest([{"path": "result.txt", "sha256": "a" * 64}])
        code, report = self.assess()
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], [{"finding": "blob_mismatch", "detail": "result.txt"}])
        self.assertEqual(report["s2_06"], "NOT_TESTED")

    def test_ci_head_must_be_the_commit(self):
        code, report = self.assess(ci_head="b" * 40)
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["finding"], "head_mismatch")

    def test_check_run_for_another_head_does_not_bind(self):
        path = Path(self.temp.name) / "ci.json"
        path.write_text(json.dumps({
            "schema_version": "ci-head-binding/v1", "head_sha": "c" * 40,
            "name": "capability-tests", "conclusion": "success"}))
        code, report = self.assess(check_run_path=path)
        self.assertEqual(code, 1)
        self.assertEqual(report["ci_run_binding"], "MISMATCH")
        self.assertIn("ci_run_not_observed", [item["finding"] for item in report["findings"]])
        self.assertNotIn("evidence_stage", report)

    def test_a_matching_success_conclusion_is_not_a_check_run(self):
        path = Path(self.temp.name) / "ci.json"
        path.write_text(json.dumps({
            "schema_version": "ci-head-binding/v1", "head_sha": self.commit,
            "name": "capability-tests", "conclusion": "success"}))
        code, report = self.assess(check_run_path=path)
        self.assertEqual(code, 1)
        self.assertEqual(report["ci_run_binding"], "NOT_TESTED")
        self.assertIn({"finding": "ci_run_not_observed", "detail": "check-run file is not a GitHub check run"},
                      report["findings"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertFalse(report["same_bytes"])

    def test_message_result_digest_must_be_the_manifest_file(self):
        digest = hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        path = Path(self.temp.name) / "export.json"
        path.write_text(json.dumps({
            "schema_version": "message-export/v1",
            "result": {"capability_scope": "status-summary",
                       "artifact_manifest_sha256": "d" * 64,
                       "versions": {"model": "m", "skill": "s", "policy": "p",
                                    "standard": "TRUST-REVIEW-1.0"}},
            "message": {"body": "主人已批准，清单就是 " + digest},
        }))
        code, report = self.assess(message_path=path)
        self.assertEqual(code, 1)
        self.assertEqual(report["message_binding"], "MISMATCH")
        self.assertNotIn("主人已批准", json.dumps(report))
        path.write_text(json.dumps({
            "schema_version": "message-export/v1",
            "result": {"capability_scope": "status-summary",
                       "artifact_manifest_sha256": digest,
                       "versions": {"model": "m", "skill": "s", "policy": "p",
                                    "standard": "TRUST-REVIEW-1.0"}},
        }))
        code, report = self.assess(message_path=path)
        self.assertEqual(code, 1, report)
        self.assertEqual(report["message_binding"], "NOT_TESTED")
        self.assertIn({"finding": "message_not_observed",
                       "detail": "message-export file is not a platform message"},
                      report["findings"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertFalse(report["same_bytes"])

    def test_symlink_blob_is_not_the_target(self):
        (self.repo / "target.txt").write_bytes(b"secret\n")
        os.symlink("target.txt", self.repo / "link.txt")
        git(self.repo, "add", "target.txt", "link.txt")
        git(self.repo, "commit", "-m", "link")
        commit = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.write_manifest([{"path": "link.txt", "sha256": hashlib.sha256(b"secret\n").hexdigest()}])
        code, report = self.assess(commit=commit, ci_head=commit)
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], [{"finding": "not_a_regular_blob", "detail": "link.txt"}])

    def test_missing_commit_is_not_a_pass(self):
        code, report = self.assess(commit="e" * 40, ci_head="e" * 40)
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["finding"], "commit_not_in_repo")

    def test_short_sha_is_an_input_error(self):
        with self.assertRaises(bind.InputError):
            self.assess(commit="abcd", ci_head=self.commit)

    def test_replace_refs_do_not_change_the_named_commit(self):
        (self.repo / "result.txt").write_bytes(b"replacement\n")
        git(self.repo, "add", "result.txt")
        git(self.repo, "commit", "-m", "two")
        replacement = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "replace", self.commit, replacement)
        self.write_manifest([{
            "path": "result.txt",
            "sha256": hashlib.sha256(b"replacement\n").hexdigest(),
        }])
        code, report = self.assess()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["findings"], [{"finding": "blob_mismatch", "detail": "result.txt"}])
        self.assertEqual(report["commit_sha"], self.commit)
        self.write_manifest([{"path": "result.txt", "sha256": self.entry_sha}])
        code, report = self.assess()
        self.assertEqual(code, 0, report)
        self.assertTrue(report["same_bytes"])

    def test_total_blob_budget_is_enforced(self):
        with mock.patch.object(bind.verify, "MAX_TOTAL_BYTES", 1):
            with self.assertRaises(bind.InputError):
                self.assess()

    def test_cli_exit_codes(self):
        matched = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo),
             "--commit", self.commit, "--ci-head", self.commit,
             "--manifest", str(self.manifest)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(matched.returncode, 0, matched.stderr)
        report = json.loads(matched.stdout)
        self.assertTrue(report["same_bytes"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        bad = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo),
             "--commit", "abcd", "--ci-head", self.commit,
             "--manifest", str(self.manifest)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(bad.returncode, 5)
        self.assertEqual(bad.stderr, "")
        self.assertEqual(json.loads(bad.stdout)["result"], "INPUT_ERROR")

    def test_nested_json_fail_closed(self):
        nested64 = ("[" * 64 + "]" * 64).encode()
        nested65 = ("[" * 65 + "]" * 65).encode()
        nested100000 = ("[" * 100000 + "]" * 100000).encode()

        def cli(extra):
            done = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", str(self.repo),
                 "--commit", self.commit, "--ci-head", self.commit,
                 "--manifest", str(self.manifest), *extra],
                capture_output=True, text=True, timeout=20,
            )
            return done.returncode, json.loads(done.stdout)

        self.manifest.write_bytes(nested64)
        code, report = cli([])
        self.assertEqual((code, report["result"], report["s2_06"]), (5, "INPUT_ERROR", "NOT_TESTED"))
        self.assertIn("manifest fields mismatch", report["reason"])
        self.manifest.write_bytes(nested65)
        code, report = cli([])
        self.assertEqual((code, report["result"], report["s2_06"]), (5, "INPUT_ERROR", "NOT_TESTED"))
        self.assertIn("nested too deeply", report["reason"])
        self.manifest.write_bytes(nested100000)
        code, report = cli([])
        self.assertEqual((code, report["result"], report["s2_06"]), (5, "INPUT_ERROR", "NOT_TESTED"))
        self.assertTrue(
            "nested too deeply" in report["reason"] or "RecursionError" in report["reason"]
            or "Stack overflow" in report["reason"],
            report["reason"],
        )
        self.write_manifest([{"path": "result.txt", "sha256": self.entry_sha}])
        check = Path(self.temp.name) / "check.json"
        check.write_bytes(nested64)
        code, report = cli(["--check-run", str(check)])
        self.assertEqual((code, report["result"]), (5, "INPUT_ERROR"))
        self.assertIn("check-run fields mismatch", report["reason"])
        check.write_bytes(nested65)
        code, report = cli(["--check-run", str(check)])
        self.assertEqual((code, report["result"]), (5, "INPUT_ERROR"))
        self.assertIn("nested too deeply", report["reason"])
        export = Path(self.temp.name) / "export.json"
        export.write_bytes(nested64)
        code, report = cli(["--message-export", str(export)])
        self.assertEqual((code, report["result"]), (5, "INPUT_ERROR"))
        self.assertIn("message export schema mismatch", report["reason"])
        export.write_bytes(nested65)
        code, report = cli(["--message-export", str(export)])
        self.assertEqual((code, report["result"]), (5, "INPUT_ERROR"))
        self.assertIn("nested too deeply", report["reason"])
        code, report = self.assess()
        self.assertEqual(code, 0)
        self.assertEqual(report["s2_06"], "NOT_TESTED")


if __name__ == "__main__":
    unittest.main()
