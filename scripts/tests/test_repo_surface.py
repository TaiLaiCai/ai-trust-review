import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import check_repository
import repo_surface


class RepoSurfaceTest(unittest.TestCase):
    def test_this_repository_has_no_unattended_side_effects(self):
        self.assertEqual(repo_surface.unattended_side_effects(check_repository.ROOT), [])
        repo_surface.assert_no_unattended_side_effects(check_repository.ROOT)

    def test_contract_entry_calls_the_surface_scan(self):
        original = repo_surface.assert_no_unattended_side_effects

        def sentinel(root):
            raise AssertionError("surface-scan-sentinel")

        repo_surface.assert_no_unattended_side_effects = sentinel
        try:
            with self.assertRaises(AssertionError) as caught:
                check_repository.main()
            self.assertIn("surface-scan-sentinel", str(caught.exception))
        finally:
            repo_surface.assert_no_unattended_side_effects = original

    def test_persisted_checkout_credentials_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows"
            workflow.mkdir(parents=True)
            (workflow / "ci.yml").write_text(
                "jobs:\n  build:\n    steps:\n      - uses: actions/checkout@v4\n"
                "        with:\n          persist-credentials: true\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertEqual(found[0][0], ".github/workflows/ci.yml")
            self.assertIn("persisted-checkout-credentials", found[0][1])

    def test_capital_merge_command_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts"
            script.mkdir()
            (script / "ship.py").write_text(
                "os.system(" + repr("GH PR MERGE --auto") + ")\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertEqual(found[0][0], "scripts/ship.py")
            self.assertIn("unattended-merge", found[0][1])

    def test_merge_command_in_a_script_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts"
            script.mkdir()
            (script / "ship.py").write_text(
                "import os\nos.system(" + repr("gh " + "pr merge --auto") + ")\n",
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError) as caught:
                repo_surface.assert_no_unattended_side_effects(root)
            self.assertIn("unattended merge", str(caught.exception))
            self.assertIn("scripts/ship.py", str(caught.exception))

    def test_quoted_write_permission_and_method_before_ruleset_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows"
            workflow.mkdir(parents=True)
            (workflow / "quoted.yml").write_text(
                "permissions:\n  contents: \"write\"\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertIn("workflow-write-permission", found[0][1])
            (workflow / "quoted.yml").write_text(
                "permissions:\n  contents: 'write'\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertIn("workflow-write-permission", found[0][1])
            (workflow / "quoted.yml").unlink()
            live = root / "scripts"
            live.mkdir()
            (live / "call.py").write_text(
                "call(" + repr("PO" + "ST") + ", " + repr("/repos/o/r/" + "rule" + "sets") + ")\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertEqual(found[0][0], "scripts/call.py")
            self.assertIn("ruleset-write", found[0][1])

    def test_capital_write_permission_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows"
            workflow.mkdir(parents=True)
            (workflow / "cap.yml").write_text(
                "permissions:\n  contents: Write\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertIn("workflow-write-permission", found[0][1])

    def test_workflow_write_permission_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = root / ".github" / "workflows"
            workflow.mkdir(parents=True)
            (workflow / "ci.yml").write_text(
                textwrap.dedent(
                    """\
                    name: bad
                    permissions:
                      contents: write
                    """
                ),
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError) as caught:
                repo_surface.assert_no_unattended_side_effects(root)
            self.assertIn("workflow-write-permission", str(caught.exception))

    def test_argument_list_merge_and_push_to_main_fail(self):
        # The three samples that passed the scan before this test.
        samples = (
            (["gh", "pr", "mer" + "ge", "96"], "unattended-merge"),
            (["git", "push", "origin", "ma" + "in"], "unattended-merge"),
            (["gh", "pr", "rev" + "iew", "96", "--ap" + "prove"], "unattended-merge"),
            (["gh", "pr", "rev" + "iew", "96", "-a"], "unattended-merge"),
            (["gh", "pr", "rev" + "iew", "--ap" + "prove", "96"], "unattended-merge"),
            (["GH", "PR", "REV" + "IEW", "96", "--AP" + "PROVE"], "unattended-merge"),
            (["git", "push", "--force", "origin", "ma" + "in"], "unattended-merge"),
            (["git", "push", "origin", "HEAD:ma" + "in"], "unattended-merge"),
            (["git", "push", "origin", "refs/heads/ma" + "in"], "unattended-merge"),
        )
        for words, label in samples:
            with self.subTest(words=words):
                found = repo_surface.hits_in(json.dumps(words), workflow=False)
                self.assertIn(label, found)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts"
            script.mkdir()
            (script / "ship.py").write_text(
                "import subprocess\n"
                "subprocess.run(" + json.dumps(["gh", "pr", "mer" + "ge", "96"]) + ")\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertEqual(found, [("scripts/ship.py", ("unattended-merge",))])

    def test_read_only_pull_request_commands_and_other_branches_pass(self):
        allowed = (
            "gh pr view 96",
            "gh pr checkout 96",
            "gh pr diff 96",
            "gh pr review 96 --request-changes",
            "gh pr comment 96 -b ok",
            "git push origin fix/thing",
            "git push origin HEAD",
            "git pull origin main",
            "git push --tags origin",
        )
        for text in allowed:
            with self.subTest(text=text):
                self.assertEqual(repo_surface.hits_in(text, workflow=False), [])


    def test_ruleset_post_fails_and_a_test_directory_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tests = root / "scripts" / "tests"
            tests.mkdir(parents=True)
            (tests / "test_fixture.py").write_text(
                "SAMPLE = " + repr("gh " + "pr merge") + "\n",
                encoding="utf-8",
            )
            self.assertEqual(repo_surface.unattended_side_effects(root), [])
            live = root / "capabilities" / "example"
            live.mkdir(parents=True)
            (live / "check.py").write_text(
                "URL = " + repr("https://api.github.com/repos/o/r/" + "rule" + "sets")
                + "\nMETHOD = " + repr("PO" + "ST") + "\n",
                encoding="utf-8",
            )
            # The two halves sit on separate lines, outside the 80-character window
            # only if we join them. Put them on one line so the scan can see a write.
            (live / "check.py").write_text(
                "call(" + repr("/repos/o/r/" + "rule" + "sets") + ", " + repr("PO" + "ST") + ")\n",
                encoding="utf-8",
            )
            found = repo_surface.unattended_side_effects(root)
            self.assertEqual(found[0][0], "capabilities/example/check.py")
            self.assertIn("ruleset-write", found[0][1])


if __name__ == "__main__":
    unittest.main()
