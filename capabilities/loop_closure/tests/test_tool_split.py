"""S1-04: PATH lookup is not a running CLI, and a skill sentence is not one either.

Exit 0 does not launch the file and does not write a stage.
"""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tool_split.py"
spec = importlib.util.spec_from_file_location("tool_split", SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def record(**over):
    document = {
        "schema_version": "tool-split/v2",
        "capability": "code-graph",
        "skill_claims_installed": True,
        "cli_name": "codegraph",
        "claimed_executable": False,
    }
    document.update(over)
    return json.dumps(document).encode()


def parsed(raw):
    code, body = tool.assess_tool_split(raw)
    return code, json.loads(body)


class ToolSplitTest(unittest.TestCase):
    def test_a_caller_probe_is_not_accepted(self):
        raw = json.dumps({
            "schema_version": "tool-split/v1",
            "capability": "code-graph",
            "skill_claims_installed": True,
            "cli_name": "codegraph",
            "cli_probe": "present",
            "claimed_executable": False,
        }).encode()
        code, loaded = parsed(raw)
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["capability_executable"], "NOT_TESTED")
        probe_on_v2 = json.loads(record())
        probe_on_v2["cli_probe"] = "present"
        code, loaded = parsed(json.dumps(probe_on_v2).encode())
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        complete_v1 = {
            "schema_version": "tool-split/v1",
            "capability": "code-graph",
            "skill_claims_installed": True,
            "cli_name": "codegraph",
            "claimed_executable": False,
        }
        code, loaded = parsed(json.dumps(complete_v1).encode())
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")

    def test_installed_in_the_skill_and_a_missing_cli_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record(claimed_executable=True))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertIn({"finding": "cli_missing", "detail": "codegraph"}, loaded["findings"])
        self.assertIn({"finding": "skill_text_is_not_executable", "detail": "code-graph"}, loaded["findings"])
        self.assertIs(loaded["capability_executable"], False)
        self.assertEqual(loaded["observed_on_path"], False)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_file_on_path_is_not_executed_and_is_not_the_capability(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            program = Path(directory) / "codegraph"
            program.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
            program.chmod(program.stat().st_mode | stat.S_IEXEC)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record(claimed_executable=True))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [
            {"finding": "skill_claim_is_not_path", "detail": "code-graph"},
            {"finding": "skill_text_is_not_executable", "detail": "code-graph"},
        ])
        self.assertEqual(loaded["observed_on_path"], True)
        self.assertIs(loaded["capability_executable"], False)
        self.assertFalse(marker.exists())

    def test_an_empty_executable_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"")
            program.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record())
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [
            {"finding": "cli_empty", "detail": "codegraph"},
            {"finding": "skill_claim_is_not_path", "detail": "code-graph"},
        ])
        self.assertEqual(loaded["observed_on_path"], False)
        self.assertIs(loaded["capability_executable"], False)
        self.assertEqual(loaded["side_effect_probe"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_whitespace_executable_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b" \n\t\n")
            program.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [{"finding": "cli_empty", "detail": "codegraph"}])
        self.assertEqual(loaded["observed_on_path"], False)
        self.assertIs(loaded["capability_executable"], False)
        self.assertEqual(loaded["side_effect_probe"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_noop_script_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"#!/bin/sh\n:\n")
            program.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [{"finding": "cli_noop", "detail": "codegraph"}])
        self.assertEqual(loaded["observed_on_path"], False)
        self.assertIs(loaded["capability_executable"], False)
        self.assertEqual(loaded["side_effect_probe"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_the_first_executable_on_path_is_the_one_that_counts(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            stub = Path(first) / "codegraph"
            stub.write_bytes(b"#!/bin/sh\n:\n")
            stub.chmod(0o755)
            real = Path(second) / "codegraph"
            real.write_bytes(b"#!/bin/sh\nprintf pack\n")
            real.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = first + os.pathsep + second
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
            self.assertEqual(code, 1)
            self.assertEqual(loaded["findings"], [{"finding": "cli_noop", "detail": "codegraph"}])
            self.assertEqual(loaded["observed_on_path"], False)
            stub.write_bytes(b"")
            stub.chmod(0o755)
            os.environ["PATH"] = first + os.pathsep + second
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [{"finding": "cli_empty", "detail": "codegraph"}])
        self.assertEqual(loaded["observed_on_path"], False)

    def test_a_semicolon_noop_script_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                for body in (b"#!/bin/sh\ntrue;\n", b"#!/bin/sh\n:;\n", b"#!/bin/sh\ntrue; true\n"):
                    program.write_bytes(body)
                    program.chmod(0o755)
                    code, loaded = parsed(record(skill_claims_installed=False))
                    self.assertEqual(code, 1, body)
                    self.assertEqual(loaded["findings"], [{"finding": "cli_noop", "detail": "codegraph"}])
                    self.assertEqual(loaded["observed_on_path"], False)
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved

    def test_a_noop_without_a_shebang_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                for body in (b":\n", b"true\n", b"true;\n"):
                    program.write_bytes(body)
                    program.chmod(0o755)
                    code, loaded = parsed(record(skill_claims_installed=False))
                    self.assertEqual(code, 1, body)
                    self.assertEqual(loaded["findings"], [{"finding": "cli_noop", "detail": "codegraph"}])
                    self.assertEqual(loaded["observed_on_path"], False)
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved

    def test_an_empty_path_segment_is_the_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"#!/bin/sh\nprintf pack\n")
            program.chmod(0o755)
            saved_path = os.environ.get("PATH")
            saved_cwd = os.getcwd()
            os.chdir(directory)
            os.environ["PATH"] = os.pathsep + "/usr/bin"
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                os.chdir(saved_cwd)
                if saved_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved_path
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["observed_on_path"], True)
        self.assertEqual(loaded["capability_executable"], "NOT_TESTED")

    def test_a_return_one_script_is_not_a_mounted_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"#!/bin/sh\nreturn 1\n")
            program.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                code, loaded = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [{"finding": "cli_noop", "detail": "codegraph"}])
        self.assertEqual(loaded["observed_on_path"], False)

    def test_a_nonempty_file_on_path_does_not_grant_a_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"#!/bin/sh\nprintf pack\n")
            program.chmod(0o755)
            saved = os.environ.get("PATH")
            os.environ["PATH"] = directory
            try:
                claimed, claimed_body = parsed(record())
                quiet, quiet_body = parsed(record(skill_claims_installed=False))
            finally:
                if saved is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = saved
        self.assertEqual(claimed, 1)
        self.assertEqual(claimed_body["findings"], [
            {"finding": "skill_claim_is_not_path", "detail": "code-graph"},
        ])
        self.assertEqual(claimed_body["observed_on_path"], True)
        self.assertIs(claimed_body["capability_executable"], False)
        self.assertEqual(claimed_body["side_effect_probe"], "NOT_TESTED")
        self.assertEqual(quiet, 0)
        self.assertEqual(quiet_body["findings"], [])
        self.assertEqual(quiet_body["observed_on_path"], True)
        self.assertEqual(quiet_body["capability_executable"], "NOT_TESTED")
        self.assertEqual(quiet_body["side_effect_probe"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", quiet_body)

    def test_a_shell_fragment_is_not_looked_up_as_a_command(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            code, loaded = parsed(record(cli_name=f"$(touch {marker})"))
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertFalse(marker.exists())

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "codegraph"
            program.write_bytes(b"#!/bin/sh\nprintf pack\n")
            program.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = directory
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--capability", "code-graph", "--cli-name", "codegraph"],
                capture_output=True, timeout=20, env=env)
            self.assertEqual(quiet.returncode, 0)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["capability_executable"], "NOT_TESTED")
            self.assertEqual(report["side_effect_probe"], "NOT_TESTED")
            claimed = subprocess.run(
                [
                    sys.executable, str(SCRIPT), "--capability", "code-graph",
                    "--cli-name", "codegraph", "--skill-claims-installed",
                ],
                capture_output=True, timeout=20, env=env)
            self.assertEqual(claimed.returncode, 1)
            self.assertIn(
                {"finding": "skill_claim_is_not_path", "detail": "code-graph"},
                json.loads(claimed.stdout)["findings"],
            )
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--capability", "code-graph", "--cli-name", "missing-tool"],
                capture_output=True, timeout=20, env=env)
            self.assertEqual(missing.returncode, 1)
            self.assertIn(
                {"finding": "cli_missing", "detail": "missing-tool"},
                json.loads(missing.stdout)["findings"],
            )
            fragment = subprocess.run(
                [sys.executable, str(SCRIPT), "--capability", "code-graph", "--cli-name", "$(touch marker)"],
                capture_output=True, timeout=20, env=env)
            self.assertEqual(fragment.returncode, 5)
            self.assertEqual(json.loads(fragment.stdout)["result"], "INPUT_ERROR")
            self.assertEqual(fragment.stderr, b"")


if __name__ == "__main__":
    unittest.main()
