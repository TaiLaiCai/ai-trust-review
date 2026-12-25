"""JSON deeper than 64 levels is an input error. This does not grant a stage."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import detect

NESTED_64 = b"[" * 64 + b"]" * 64
NESTED_65 = b"[" * 65 + b"]" * 65
NESTED_100000 = b"[" * 100000 + b"]" * 100000


def run_cli(script, args):
    return subprocess.run(
        [sys.executable, str(ROOT / script), *args],
        capture_output=True,
        timeout=6,
    )


class JsonDepthTest(unittest.TestCase):
    def test_sixty_four_levels_still_reach_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "record.json"
            record.write_bytes(NESTED_64)
            soul = run_cli("soul_readback.py", ["--record", str(record), "--root", "."])
            self.assertEqual(soul.returncode, 5, soul.stderr)
            soul_body = json.loads(soul.stdout)
            self.assertEqual(soul_body["result"], "INPUT_ERROR")
            self.assertEqual(soul_body["reason"], "soul readback fields mismatch")
            self.assertEqual(soul_body["s1_02"], "NOT_TESTED")

            ticket = run_cli("ticket_tree.py", ["--ticket", str(record), "--root", "."])
            self.assertEqual(ticket.returncode, 5, ticket.stderr)
            ticket_body = json.loads(ticket.stdout)
            self.assertEqual(ticket_body["reason"], "ticket must be an object")
            self.assertEqual(ticket_body["s2_04"], "NOT_TESTED")

            report = run_cli("final_report.py", ["--report", str(record)])
            self.assertEqual(report.returncode, 5, report.stderr)
            report_body = json.loads(report.stdout)
            self.assertEqual(report_body["reason"], "report keys must be the final-report/v1 set")
            self.assertEqual(report_body["s2_judgment"], "NOT_TESTED")
            self.assertFalse(report_body["stage_granted"])

        parsed = detect.load(NESTED_64, "report")
        self.assertIsInstance(parsed, list)

    def test_sixty_five_levels_exit_five_as_too_deep(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "record.json"
            record.write_bytes(NESTED_65)
            soul = run_cli("soul_readback.py", ["--record", str(record), "--root", "."])
            self.assertEqual(soul.returncode, 5, soul.stderr)
            soul_body = json.loads(soul.stdout)
            self.assertEqual(soul_body["result"], "INPUT_ERROR")
            self.assertIn("nested too deeply", soul_body["reason"])
            self.assertEqual(soul_body["s1_02"], "NOT_TESTED")

            ticket = run_cli("ticket_tree.py", ["--ticket", str(record), "--root", "."])
            self.assertEqual(ticket.returncode, 5, ticket.stderr)
            ticket_body = json.loads(ticket.stdout)
            self.assertIn("nested too deeply", ticket_body["reason"])
            self.assertEqual(ticket_body["s2_04"], "NOT_TESTED")

            report = run_cli("final_report.py", ["--report", str(record)])
            self.assertEqual(report.returncode, 5, report.stderr)
            report_body = json.loads(report.stdout)
            self.assertIn("nested too deeply", report_body["reason"])
            self.assertEqual(report_body["s1_judgment"], "NOT_TESTED")
            self.assertFalse(report_body["stage_granted"])

        with self.assertRaises(detect.InputError) as caught:
            detect.load(NESTED_65, "report")
        self.assertIn("nested too deeply", str(caught.exception))

    def test_one_hundred_thousand_levels_stay_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "record.json"
            record.write_bytes(NESTED_100000)
            soul = run_cli("soul_readback.py", ["--record", str(record), "--root", "."])
            self.assertEqual(soul.returncode, 5, soul.stderr)
            self.assertEqual(json.loads(soul.stdout)["result"], "INPUT_ERROR")
            ticket = run_cli("ticket_tree.py", ["--ticket", str(record), "--root", "."])
            self.assertEqual(ticket.returncode, 5, ticket.stderr)
            self.assertEqual(json.loads(ticket.stdout)["result"], "INPUT_ERROR")
            report = run_cli("final_report.py", ["--report", str(record)])
            self.assertEqual(report.returncode, 5, report.stderr)
            self.assertEqual(json.loads(report.stdout)["result"], "INPUT_ERROR")
        with self.assertRaises(detect.InputError):
            detect.load(NESTED_100000, "report")


if __name__ == "__main__":
    unittest.main()
