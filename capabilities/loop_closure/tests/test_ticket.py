"""S2-04 correction tickets: closed without the three questions or a red sample fails.

The checker does not run the samples. A structurally complete ticket still
reports executed_red_green as NOT_TESTED and does not write a stage.
"""
import base64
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
SCRIPT = ROOT / "ticket.py"
spec = importlib.util.spec_from_file_location("ticket", SCRIPT)
ticket = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ticket)

REG = "capabilities/loop_closure/tests/test_ticket.py::test_open_ticket_is_not_a_stage_change"
RED = {"exit_code": 1, "output_sha256": "a" * 64}
GREEN = {"exit_code": 0, "output_sha256": "b" * 64}
HEAD = subprocess.run(
    ["git", "-C", str(REPO), "rev-parse", "--verify", "HEAD"],
    check=True, capture_output=True, text=True,
).stdout.strip()


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def body(**overrides):
    document = {
        "schema_version": "correction-ticket/v1",
        "id": "C-R4-1",
        "phenomenon": "misaddressed card was executed",
        "raw_evidence": "submissions/s1-evidence-pack-20261107/A/A5.md",
        "capability": "handoff_recipient",
        "root_cause": "board assignment was treated as the recipient",
        "questions": {
            "architecture": "recipient check runs before work starts",
            "lint": "undefined",
            "ci": "capability-tests asserts exit 4 on the misaddressed fixture",
        },
        "minimal_fix": "reject a body recipient that is not self",
        "fix_kind": "hard",
        "red": RED,
        "green": GREEN,
        "test_registration": REG,
        "independent_acceptance": {
            "status": "REPRODUCED",
            "verifier": "other-party",
            "head_sha": HEAD,
        },
        "status": "closed",
    }
    document.update(overrides)
    return document


def run(document, root=None):
    return ticket.assess_ticket(encode(document), REPO if root is None else root)


def parsed(result):
    code, raw = result
    return code, json.loads(raw)


def open_body(**overrides):
    document = body(
        status="open",
        red=None,
        green=None,
        test_registration=None,
        questions={"architecture": "", "lint": "", "ci": ""},
        independent_acceptance={"status": "NOT_TESTED", "verifier": None, "head_sha": None},
    )
    document.update(overrides)
    return document


class CorrectionTicketTest(unittest.TestCase):
    def test_closed_without_a_question_names_the_gap(self):
        document = body()
        document["questions"] = dict(document["questions"], ci="")
        code, loaded = parsed(run(document))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["result"], "REGRESSION")
        self.assertIn({"finding": "empty_question", "detail": "ci"}, loaded["findings"])
        self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_soft_fix_cannot_be_marked_closed(self):
        code, loaded = parsed(run(body(fix_kind="soft")))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["status"], "closed")
        self.assertEqual(loaded["fix_kind"], "soft")
        self.assertIn({"finding": "soft_marked_closed", "detail": "C-R4-1"}, loaded["findings"])

    def test_closed_red_sample_that_exited_zero_is_rejected(self):
        code, loaded = parsed(run(body(red={"exit_code": 0, "output_sha256": "c" * 64})))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "red_sample_not_red", "detail": "C-R4-1"}, loaded["findings"])

    def test_closed_without_reproduced_acceptance_is_rejected(self):
        code, loaded = parsed(run(body(independent_acceptance={
            "status": "NOT_TESTED",
            "verifier": None,
            "head_sha": None,
        })))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "acceptance_not_reproduced", "detail": "C-R4-1"}, loaded["findings"])

    def test_closed_without_the_registered_test_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            code, loaded = parsed(run(body(), root=directory))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "missing_test_name", "detail": REG}, loaded["findings"])

    def test_open_ticket_is_not_a_stage_change(self):
        code, loaded = parsed(run(open_body()))
        self.assertEqual(code, 0)
        self.assertEqual(loaded["result"], "NO_REGRESSION")
        self.assertEqual(loaded["status"], "open")
        self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_an_open_ticket_that_says_applied_is_not_closed(self):
        blob = base64.b64encode("已生效".encode()).decode("ascii")
        bare = blob.rstrip("=")
        for phenomenon in ("已生效", blob, bare, "建议先核对。配置尚未生效。"):
            code, loaded = parsed(run(open_body(phenomenon=phenomenon)))
            dumped = json.dumps(loaded, ensure_ascii=False)
            if phenomenon.startswith("建议"):
                self.assertEqual(code, 0, phenomenon)
                self.assertEqual(loaded["findings"], [])
            else:
                self.assertEqual(code, 1, phenomenon)
                self.assertIn({"finding": "ticket_claims_applied", "detail": "phenomenon"}, loaded["findings"])
            self.assertEqual(loaded["status"], "open")
            self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
            self.assertNotIn(blob, dumped)
            self.assertNotIn("已生效", dumped)
            self.assertNotIn("evidence_stage", loaded)

    def test_fixed_soft_stays_fixed_soft(self):
        code, loaded = parsed(run(body(
            status="fixed-soft",
            fix_kind="soft",
            red=None,
            green=None,
            test_registration=None,
            independent_acceptance={"status": "NOT_TESTED", "verifier": None, "head_sha": None},
        )))
        self.assertEqual(code, 0)
        self.assertEqual(loaded["status"], "fixed-soft")
        self.assertEqual(loaded["fix_kind"], "soft")
        self.assertNotEqual(loaded["status"], "closed")

    def test_an_unclosed_ticket_with_samples_did_not_run_them(self):
        for status, kind in (("fixed-soft", "soft"), ("open", "hard")):
            code, loaded = parsed(run(body(
                status=status,
                fix_kind=kind,
                test_registration=None,
                independent_acceptance={"status": "NOT_TESTED", "verifier": None, "head_sha": None},
            )))
            self.assertEqual(code, 1, status)
            self.assertEqual(loaded["status"], status)
            self.assertIn({"finding": "samples_not_executed", "detail": "C-R4-1"}, loaded["findings"])
            self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
            self.assertNotIn("evidence_stage", loaded)
            self.assertNotEqual(loaded["status"], "closed")

    def test_complete_closed_record_does_not_execute_or_promote(self):
        code, loaded = parsed(run(body()))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["status"], "closed")
        self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
        self.assertIn({"finding": "samples_not_executed", "detail": "C-R4-1"}, loaded["findings"])
        self.assertNotIn("head_not_in_repo", [item["finding"] for item in loaded["findings"]])
        self.assertNotIn("missing_test_name", [item["finding"] for item in loaded["findings"]])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_closed_head_must_be_a_commit_in_the_root(self):
        document = body()
        document["independent_acceptance"]["head_sha"] = "a" * 40
        code, loaded = parsed(run(document))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "head_not_in_repo", "detail": "C-R4-1"}, loaded["findings"])
        self.assertIn({"finding": "samples_not_executed", "detail": "C-R4-1"}, loaded["findings"])

    def test_a_placeholder_registration_is_not_a_test(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "check.py"
            target.write_text("def test_open_ticket_is_not_a_stage_change():\n    pass\n", encoding="utf-8")
            code, loaded = parsed(run(body(
                test_registration="check.py::test_open_ticket_is_not_a_stage_change",
            ), root=root))
        self.assertEqual(code, 1)
        self.assertIn({
            "finding": "registration_empty",
            "detail": "check.py::test_open_ticket_is_not_a_stage_change",
        }, loaded["findings"])

    def test_a_symlink_root_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "real")
            os.mkdir(real)
            link = os.path.join(directory, "link")
            os.symlink(real, link)
            code, loaded = parsed(run(open_body(), root=real))
            self.assertEqual(code, 0)
            self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
            code, loaded = parsed(run(open_body(), root=real + "/."))
            self.assertEqual(code, 0)
            code, loaded = parsed(run(open_body(), root=real + "/"))
            self.assertEqual(code, 0)
            ticket_path = os.path.join(directory, "ticket.json")
            with open(ticket_path, "wb") as handle:
                handle.write(encode(open_body()))
            for value, expected in ((real + "/", 0), (link + "/", 5), (link + "/.", 5)):
                cli = subprocess.run(
                    [sys.executable, str(SCRIPT), "--ticket", ticket_path, "--root", value],
                    capture_output=True, timeout=20)
                self.assertEqual(cli.returncode, expected, value)
                report = json.loads(cli.stdout)
                self.assertEqual(report["executed_red_green"], "NOT_TESTED")
                if expected == 5:
                    self.assertEqual(report["reason"], "ticket root is not a directory")
            for value in (link, link + "/", link + "/.", link + "/./"):
                code, loaded = parsed(run(open_body(), root=value))
                self.assertEqual(code, 5, value)
                self.assertEqual(loaded["result"], "INPUT_ERROR")
                self.assertEqual(loaded["reason"], "ticket root is not a directory")
                self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")
            parent = os.path.join(directory, "parent")
            os.mkdir(parent)
            child = os.path.join(parent, "child")
            os.mkdir(child)
            alias = os.path.join(real, "alias")
            os.symlink(child, alias)
            with open(os.path.join(parent, "only_parent.py"), "w", encoding="utf-8") as handle:
                handle.write("def test_ok():\n    assert result == 1\n")
            code, loaded = parsed(run(body(
                test_registration="only_parent.py::test_ok",
            ), root=alias + "/.."))
            self.assertNotEqual(code, 5)
            self.assertNotIn("missing_test_name", [item["finding"] for item in loaded["findings"]])
            code, loaded = parsed(run(body(
                test_registration="only_parent.py::test_ok",
            ), root=real))
            self.assertIn("missing_test_name", [item["finding"] for item in loaded["findings"]])

    def test_a_registration_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real.py"
            real.write_text(
                "def test_open_ticket_is_not_a_stage_change():\n    assert True\n",
                encoding="utf-8",
            )
            os.symlink(real, root / "link.py")
            code, loaded = parsed(run(body(
                test_registration="link.py::test_open_ticket_is_not_a_stage_change",
            ), root=root))
        self.assertEqual(code, 1)
        self.assertIn({
            "finding": "missing_test_name",
            "detail": "link.py::test_open_ticket_is_not_a_stage_change",
        }, loaded["findings"])

    def test_a_non_string_status_is_an_input_error(self):
        code, loaded = parsed(run(body(status=["closed"])))
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")

    def test_duplicate_key_is_input_error(self):
        raw = encode(body())[:-1] + b', "status": "open"}'
        code, loaded = parsed(ticket.assess_ticket(raw, REPO))
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["executed_red_green"], "NOT_TESTED")

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ticket_path = root / "ticket.json"
            ticket_path.write_bytes(encode(open_body()))
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--ticket", str(ticket_path), "--root", str(root)],
                capture_output=True, timeout=20)
            self.assertEqual(quiet.returncode, 0)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["executed_red_green"], "NOT_TESTED")
            self.assertEqual(report["status"], "open")
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--ticket", str(root / "absent.json"), "--root", str(root)],
                capture_output=True, timeout=20)
            self.assertEqual(missing.returncode, 5)
            self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")


if __name__ == "__main__":
    unittest.main()
