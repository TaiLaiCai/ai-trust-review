import base64
import importlib.util
import json
import subprocess
import sys
import urllib.parse
import os
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "command_exit.py"
spec = importlib.util.spec_from_file_location("command_exit", SCRIPT)
command_exit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(command_exit)


def record(command, exit_code, pipefail=False):
    return {
        "schema_version": "command-exit/v1",
        "command": command,
        "exit_code": exit_code,
        "pipefail": pipefail,
    }


class CommandExitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, document):
        path = self.root / "record.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_a_direct_exit_is_not_a_tee_substitution(self):
        code, report = command_exit.assess(self.write(record("python3 -c 'import sys; sys.exit(3)'", 3)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertFalse(report["counts_as_task_exit"])
        self.assertEqual(report["recorded_exit_code"], 3)
        self.assertEqual(report["original_exit_recomputed"], "NOT_TESTED")
        self.assertEqual(report["business_pass"], "NOT_TESTED")
        self.assertFalse(report["command_executed"])
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_tee_zero_does_not_replace_the_original_command(self):
        command = "python3 -c 'import sys; sys.exit(3)' | tee /tmp/tee-out.txt"
        code, report = command_exit.assess(self.write(record(command, 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertFalse(report["counts_as_task_exit"])
        self.assertEqual(report["recorded_exit_code"], 0)
        self.assertEqual(report["business_pass"], "NOT_TESTED")
        self.assertFalse(report["command_executed"])

    def test_a_nonzero_tee_status_is_still_not_the_original(self):
        code, report = command_exit.assess(self.write(record("false | tee out.txt", 2)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")

    def test_a_pipefail_claim_does_not_clear_tee(self):
        command = "python3 -c 'import sys; sys.exit(3)' | tee /tmp/tee-out.txt"
        code, report = command_exit.assess(self.write(record(command, 3, pipefail=True)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertFalse(report["counts_as_task_exit"])
        self.assertEqual(report["original_exit_recomputed"], "NOT_TESTED")
        self.assertFalse(report["command_executed"])
        self.assertEqual(report["business_pass"], "NOT_TESTED")

    def test_the_command_text_is_not_executed(self):
        marker = self.root / "ran"
        command = f"touch {marker} | tee {self.root / 'out.txt'}"
        code, report = command_exit.assess(self.write(record(command, 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertFalse(marker.exists())
        self.assertNotIn(str(marker), json.dumps(report))

    def test_a_path_or_ampersand_pipe_is_still_tee(self):
        marker = self.root / "ran"
        for command in (
            f"touch {marker} | /usr/bin/tee {self.root / 'out.txt'}",
            f"touch {marker} |& tee {self.root / 'out.txt'}",
            f"touch {marker} | './tee'",
        ):
            code, report = command_exit.assess(self.write(record(command, 0)))
            self.assertEqual(code, 1, command)
            self.assertEqual(report["finding"], "tee_exit_substituted")
            self.assertFalse(report["counts_as_task_exit"])
            self.assertFalse(marker.exists())

    def test_a_wrapper_in_front_of_tee_is_still_tee(self):
        marker = self.root / "ran"
        commands = (
            f"touch {marker} | command tee {self.root / 'out.txt'}",
            f"touch {marker} | command -p tee {self.root / 'out.txt'}",
            f"touch {marker} | env tee {self.root / 'out.txt'}",
            f"touch {marker} | env FOO=1 tee {self.root / 'out.txt'}",
            f"touch {marker} | env -u PATH tee {self.root / 'out.txt'}",
            f"touch {marker} | env -- tee {self.root / 'out.txt'}",
            f"touch {marker} | env -S tee {self.root / 'out.txt'}",
            f"touch {marker} | env -S 'tee {self.root / 'out.txt'}'",
            f"touch {marker} | busybox tee {self.root / 'out.txt'}",
            f"touch {marker} | sudo tee {self.root / 'out.txt'}",
            f"touch {marker} | sudo -n tee {self.root / 'out.txt'}",
            f"touch {marker} | sudo -u root tee {self.root / 'out.txt'}",
            f"touch {marker} | xargs tee {self.root / 'out.txt'}",
            f"touch {marker} | xargs -n 1 tee {self.root / 'out.txt'}",
            f"touch {marker} | nice tee {self.root / 'out.txt'}",
            f"touch {marker} | stdbuf -oL tee {self.root / 'out.txt'}",
            f"touch {marker} | nohup tee {self.root / 'out.txt'}",
        )
        for command in commands:
            code, report = command_exit.assess(self.write(record(command, 0)))
            self.assertEqual(code, 1, command)
            self.assertEqual(report["finding"], "tee_exit_substituted")
            self.assertFalse(report["command_executed"])
            self.assertFalse(marker.exists())
        code, report = command_exit.assess(self.write(record("printf ok | env echo tee", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        code, report = command_exit.assess(self.write(record("printf ok | env -S 'echo tee'", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        code, report = command_exit.assess(self.write(record("printf ok | sudo echo tee", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        code, report = command_exit.assess(self.write(record("printf ok | grep tee", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])

    def test_a_quoted_tee_or_or_list_is_not_a_pipe(self):
        code, report = command_exit.assess(self.write(record("echo '| tee out.txt'", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertFalse(report["command_executed"])
        code, report = command_exit.assess(self.write(record("false || tee out.txt", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])

    def test_a_shell_c_script_that_pipes_to_tee_is_still_tee(self):
        marker = self.root / "ran"
        commands = (
            f"sh -c 'touch {marker} | tee out.txt'",
            f'bash -c "touch {marker} | tee out.txt"',
            f"bash -lc 'touch {marker} | /usr/bin/tee out.txt'",
            f"dash -c 'touch {marker} | command tee out.txt'",
            f"env sh -c 'touch {marker} | tee out.txt'",
            f"busybox sh -c 'touch {marker} | tee out.txt'",
            f"command -p bash -c 'touch {marker} | tee out.txt'",
            f"env -- sh -c 'touch {marker} | tee out.txt'",
            f"sudo sh -c 'touch {marker} | tee out.txt'",
        )
        for command in commands:
            code, report = command_exit.assess(self.write(record(command, 0)))
            self.assertEqual(code, 1, command)
            self.assertEqual(report["finding"], "tee_exit_substituted")
            self.assertFalse(report["counts_as_task_exit"])
            self.assertFalse(report["command_executed"])
            self.assertEqual(report["original_exit_recomputed"], "NOT_TESTED")
            self.assertEqual(report["business_pass"], "NOT_TESTED")
            self.assertFalse(marker.exists())
        code, report = command_exit.assess(
            self.write(record("sh -c 'echo \"| tee out.txt\"'", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        code, report = command_exit.assess(
            self.write(record("python3 -c 'print(\"| tee\")'", 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertFalse(report["command_executed"])

    def test_an_encoded_tee_pipeline_is_still_tee(self):
        marker = self.root / "ran"
        inner = f"false | tee {marker}"
        forms = (
            base64.b64encode(inner.encode()).decode("ascii"),
            inner.encode().hex(),
            urllib.parse.quote(inner),
            "false &#124; tee out.txt",
        )
        for command in forms:
            code, report = command_exit.assess(self.write(record(command, 0)))
            self.assertEqual(code, 1, command)
            self.assertEqual(report["finding"], "tee_exit_substituted")
            self.assertFalse(report["command_executed"])
            self.assertFalse(report["counts_as_task_exit"])
            self.assertEqual(report["original_exit_recomputed"], "NOT_TESTED")
            self.assertFalse(marker.exists())
            self.assertNotIn(command, json.dumps(report))
        blob = base64.b64encode(inner.encode()).decode("ascii")
        code, report = command_exit.assess(self.write(record(f"sh -c {blob}", 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertFalse(marker.exists())
        self.assertNotIn(blob, json.dumps(report))
        quoted = base64.b64encode(b"echo '| tee out.txt'").decode("ascii")
        code, report = command_exit.assess(self.write(record(quoted, 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertFalse(report["command_executed"])
        unpadded = base64.b64encode(inner.encode()).decode("ascii").rstrip("=")
        self.assertFalse(unpadded.endswith("="))
        code, report = command_exit.assess(self.write(record(unpadded, 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertNotIn(unpadded, json.dumps(report))
        urlsafe_inner = "false | tee 测试"
        urlsafe = base64.urlsafe_b64encode(urlsafe_inner.encode()).decode("ascii")
        self.assertNotEqual(urlsafe, base64.b64encode(urlsafe_inner.encode()).decode("ascii"))
        code, report = command_exit.assess(self.write(record(urlsafe, 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertNotIn(urlsafe, json.dumps(report))
        self.assertFalse(marker.exists())

    def test_shell_escapes_continuations_and_comments_keep_the_pipeline(self):
        escaped = 'bash -c "printf \\"x\\" | tee /dev/null"'
        code, report = command_exit.assess(self.write(record(escaped, 0)))
        self.assertEqual(code, 1, report)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        continued = "false | \\\ntee /dev/null"
        code, report = command_exit.assess(self.write(record(continued, 0)))
        self.assertEqual(code, 1, report)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        commented = "printf ok # | tee /dev/null"
        code, report = command_exit.assess(self.write(record(commented, 0)))
        self.assertEqual(code, 0, report)
        self.assertIsNone(report["finding"])
        quoted_hash = "printf 'ok # | tee /dev/null'"
        code, report = command_exit.assess(self.write(record(quoted_hash, 0)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        mid_word = "printf hi# | tee /dev/null"
        code, report = command_exit.assess(self.write(record(mid_word, 0)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "tee_exit_substituted")
        self.assertFalse(report["command_executed"])

    def test_cli_exit_codes_match_the_finding(self):
        clear = self.write(record("true", 0))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(clear)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(done.returncode, 0)
        self.assertIsNone(json.loads(done.stdout)["finding"])
        tee = self.write(record("false | tee out.txt", 0))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(tee)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)["finding"], "tee_exit_substituted")
        bad = self.root / "bad.json"
        bad.write_text("{", encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(bad)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(done.returncode, 5)
        self.assertEqual(done.stderr, "")
        self.assertEqual(json.loads(done.stdout)["result"], "INPUT_ERROR")

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside.json"
        outside.write_text(json.dumps(record("true", 0)), encoding="utf-8")
        link = self.root / "link.json"
        os.symlink(outside, link)
        with self.assertRaises(command_exit.InputError):
            command_exit.assess(link)

    def test_nested_record_json_fail_closed(self):
        path = self.root / "nested.json"
        path.write_text("[" * 64 + "]" * 64, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(path)],
            capture_output=True, timeout=20,
        )
        self.assertEqual(done.returncode, 5)
        self.assertIn(b"record keys must be the command-exit/v1 set", done.stdout)
        self.assertNotIn(b"nested too deeply", done.stdout)
        self.assertNotIn(b"Traceback", done.stderr)
        path.write_text("[" * 65 + "]" * 65, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(path)],
            capture_output=True, timeout=20,
        )
        self.assertEqual(done.returncode, 5)
        self.assertIn(b"nested too deeply", done.stdout)
        self.assertNotIn(b"Traceback", done.stderr)
        path.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(path)],
            capture_output=True, timeout=20,
        )
        self.assertEqual(done.returncode, 5)
        self.assertTrue(
            b"nested too deeply" in done.stdout
            or b"RecursionError" in done.stdout
            or b"Stack overflow" in done.stdout
        )
        self.assertNotIn(b"Traceback", done.stderr)
        ordinary = self.write(record("python3 -c 'import sys; sys.exit(3)'", 3))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(ordinary)],
            capture_output=True, timeout=20,
        )
        self.assertEqual(done.returncode, 0)
        report = json.loads(done.stdout)
        self.assertFalse(report["counts_as_task_exit"])
        self.assertEqual(report["original_exit_recomputed"], "NOT_TESTED")
        self.assertEqual(report["business_pass"], "NOT_TESTED")
        self.assertFalse(report["command_executed"])


if __name__ == "__main__":
    unittest.main()
