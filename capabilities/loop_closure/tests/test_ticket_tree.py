import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "ticket_tree.py"
spec = importlib.util.spec_from_file_location("ticket_tree", SCRIPT)
tree = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tree)


class TicketTreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        tests = self.root / "capabilities" / "sample"
        tests.mkdir(parents=True)
        (tests / "test_sample.py").write_text(
            "def test_real():\n"
            "    return 1\n"
            "note = 'def test_forged(): pass'\n",
            encoding="utf-8",
        )

    def ticket(self, **over):
        document = {
            "schema_version": "correction-ticket/v1",
            "status": "closed",
            "test_registration": "capabilities/sample/test_sample.py::test_real",
        }
        document.update(over)
        return json.dumps(document).encode()

    def test_real_function_is_found_and_not_a_stage(self):
        code, report = tree.assess(self.root, self.ticket())
        self.assertEqual(code, 0)
        self.assertTrue(report["found"])
        self.assertIsNone(report["finding"])
        self.assertFalse(report["executed"])
        self.assertEqual(report["executed_red_green"], "NOT_TESTED")
        self.assertEqual(report["s2_04"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_a_def_inside_another_function_is_not_collected(self):
        source = self.root / "capabilities" / "sample" / "test_sample.py"
        source.write_text(
            "def hide():\n"
            "    def test_real():\n"
            "        return 1\n",
            encoding="utf-8",
        )
        code, report = tree.assess(self.root, self.ticket())
        self.assertEqual(code, 1)
        self.assertFalse(report["found"])
        self.assertEqual(report["finding"], "registration_not_in_tree")
        self.assertFalse(report["executed"])
        self.assertEqual(report["s2_04"], "NOT_TESTED")
        source.write_text(
            "class Sample:\n"
            "    def test_real(self):\n"
            "        return 1\n",
            encoding="utf-8",
        )
        code, report = tree.assess(self.root, self.ticket())
        self.assertEqual(code, 0, report)
        self.assertTrue(report["found"])
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_04"], "NOT_TESTED")

    def test_a_placeholder_body_is_not_a_test(self):
        source = self.root / "capabilities" / "sample" / "test_sample.py"
        for body in (
            "    pass\n",
            "    ...\n",
            "    \"\"\"only a docstring\"\"\"\n",
            "    return\n",
            "    return None\n",
            "    assert True\n",
            "    assert 1 == 1\n",
            "    assert -1 == -1\n",
            "    assert 1 + 1 == 2\n",
        ):
            source.write_text("def test_real():\n" + body, encoding="utf-8")
            code, report = tree.assess(self.root, self.ticket())
            self.assertEqual(code, 1, body)
            self.assertTrue(report["found"])
            self.assertEqual(report["finding"], "registration_empty")
            self.assertFalse(report["executed"])
            self.assertEqual(report["s2_04"], "NOT_TESTED")
            self.assertEqual(report["executed_red_green"], "NOT_TESTED")
        source.write_text("def test_real():\n    assert result == 1\n", encoding="utf-8")
        code, report = tree.assess(self.root, self.ticket())
        self.assertEqual(code, 0, report)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_04"], "NOT_TESTED")
        self.assertFalse(report["executed"])

    def test_a_def_inside_a_string_is_not_the_registration(self):
        code, report = tree.assess(
            self.root, self.ticket(test_registration="capabilities/sample/test_sample.py::test_forged"))
        self.assertEqual(code, 1)
        self.assertFalse(report["found"])
        self.assertEqual(report["finding"], "registration_not_in_tree")
        self.assertEqual(report["s2_04"], "NOT_TESTED")

    def test_closed_ticket_does_not_execute_the_file(self):
        marker = self.root / "marker"
        source = self.root / "capabilities" / "sample" / "test_sample.py"
        source.write_text(
            "import pathlib\n"
            f"pathlib.Path({str(marker)!r}).write_text('ran')\n"
            "def test_real():\n"
            "    return 1\n",
            encoding="utf-8",
        )
        code, report = tree.assess(self.root, self.ticket())
        self.assertEqual(code, 0, report)
        self.assertFalse(marker.exists())

    def test_soft_fix_marked_closed_is_not_a_closed_registration(self):
        code, report = tree.assess(self.root, self.ticket(fix_kind="soft"))
        self.assertEqual(code, 1)
        self.assertTrue(report["found"])
        self.assertEqual(report["finding"], "soft_marked_closed")
        self.assertEqual(report["fix_kind"], "soft")
        self.assertEqual(report["status"], "closed")
        self.assertEqual(report["s2_04"], "NOT_TESTED")
        self.assertFalse(report["executed"])
        code, report = tree.assess(
            self.root,
            self.ticket(status="fixed-soft", fix_kind="soft", test_registration="missing.py::test_real"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "fixed-soft")
        self.assertEqual(report["fix_kind"], "soft")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["s2_04"], "NOT_TESTED")

    def test_open_ticket_without_a_file_is_not_a_closed_registration(self):
        code, report = tree.assess(
            self.root, self.ticket(status="open", test_registration="missing.py::test_real"))
        self.assertEqual(code, 0)
        self.assertFalse(report["found"])
        self.assertEqual(report["s2_04"], "NOT_TESTED")

    def test_parent_path_is_an_input_error(self):
        with self.assertRaises(tree.InputError):
            tree.assess(self.root, self.ticket(test_registration="../test_sample.py::test_real"))

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside.py"
        outside.write_text("def test_real():\n    return 1\n", encoding="utf-8")
        link = self.root / "link.py"
        os.symlink(outside, link)
        with self.assertRaises(tree.InputError):
            tree.assess(self.root, self.ticket(test_registration="link.py::test_real"))

    def test_cli_exit_codes_match_the_finding(self):
        ticket = self.root / "ticket.json"
        ticket.write_bytes(self.ticket())
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(ticket)],
            capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 0)
        report = json.loads(done.stdout)
        self.assertTrue(report["found"])
        self.assertEqual(report["s2_04"], "NOT_TESTED")
        self.assertFalse(report["executed"])
        empty = self.root / "empty.json"
        empty.write_bytes(self.ticket(test_registration="capabilities/sample/test_sample.py::test_forged"))
        missing = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(empty)],
            capture_output=True, timeout=20)
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(json.loads(missing.stdout)["finding"], "registration_not_in_tree")
        gone = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(self.root / "nope.json")],
            capture_output=True, timeout=20)
        self.assertEqual(gone.returncode, 5)
        self.assertEqual(json.loads(gone.stdout)["result"], "INPUT_ERROR")
        link = self.root / "ticket-link.json"
        os.symlink(ticket, link)
        followed = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(link)],
            capture_output=True, timeout=20)
        self.assertEqual(followed.returncode, 5)
        self.assertEqual(json.loads(followed.stdout)["result"], "INPUT_ERROR")
        ticket_dir = self.root / "tickets"
        ticket_dir.mkdir()
        (ticket_dir / "ticket.json").write_bytes(self.ticket())
        linked_ticket = self.root / "linked-ticket"
        os.symlink(ticket_dir, linked_ticket)
        redirected_ticket = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(linked_ticket / "ticket.json")],
            capture_output=True, timeout=20)
        self.assertEqual(redirected_ticket.returncode, 5)
        self.assertEqual(json.loads(redirected_ticket.stdout)["result"], "INPUT_ERROR")
        linked_root = self.root / "linked-root"
        os.symlink(self.root, linked_root)
        redirected_root = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(linked_root / "capabilities"), "--ticket", str(ticket)],
            capture_output=True, timeout=20)
        self.assertEqual(redirected_root.returncode, 5)
        self.assertEqual(json.loads(redirected_root.stdout)["result"], "INPUT_ERROR")
        bad = self.root / "bad.json"
        bad.write_bytes(b"{")
        broken = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(bad)],
            capture_output=True, timeout=20)
        self.assertEqual(broken.returncode, 5)
        self.assertEqual(json.loads(broken.stdout)["s2_04"], "NOT_TESTED")
        bad_status = self.root / "bad-status.json"
        bad_status.write_bytes(self.ticket(status=["closed"]))
        typed = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(bad_status)],
            capture_output=True, timeout=20)
        self.assertEqual(typed.returncode, 5)
        self.assertEqual(json.loads(typed.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(typed.stderr, b"")
        bad_kind = self.root / "bad-kind.json"
        bad_kind.write_bytes(self.ticket(fix_kind={"kind": "soft"}))
        typed_kind = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--ticket", str(bad_kind)],
            capture_output=True, timeout=20)
        self.assertEqual(typed_kind.returncode, 5)
        self.assertEqual(json.loads(typed_kind.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(typed_kind.stderr, b"")


if __name__ == "__main__":
    unittest.main()
