"""S1-04: a skill that says the tool is installed is not a running CLI.

Exit 0 does not launch anything and does not write a stage.
"""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tool_split", ROOT / "tool_split.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def record(**over):
    document = {
        "schema_version": "tool-split/v1",
        "capability": "code-graph",
        "skill_claims_installed": True,
        "cli_name": "codegraph",
        "cli_probe": "present",
        "claimed_executable": False,
    }
    document.update(over)
    return json.dumps(document).encode()


def parsed(raw):
    code, body = tool.assess_tool_split(raw)
    return code, json.loads(body)


class ToolSplitTest(unittest.TestCase):
    def test_installed_in_the_skill_and_a_missing_cli_is_blocked(self):
        code, loaded = parsed(record(cli_probe="missing", claimed_executable=True))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "cli_missing", "detail": "codegraph"}, loaded["findings"])
        self.assertIn({"finding": "skill_text_is_not_executable", "detail": "code-graph"}, loaded["findings"])
        self.assertIs(loaded["capability_executable"], False)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_present_binary_does_not_make_the_capability_executable(self):
        code, loaded = parsed(record(cli_probe="present", claimed_executable=True))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [
            {"finding": "skill_text_is_not_executable", "detail": "code-graph"},
        ])
        self.assertIs(loaded["capability_executable"], False)
        self.assertNotIn("evidence_stage", loaded)

    def test_unprobed_cli_stays_not_tested(self):
        code, loaded = parsed(record(cli_probe="not_run", skill_claims_installed=False))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "cli_not_run", "detail": "codegraph"}, loaded["findings"])
        self.assertIs(loaded["capability_executable"], False)
        self.assertEqual(loaded["result"], "REGRESSION")

    def test_present_cli_without_an_executable_claim_is_still_not_a_stage(self):
        code, loaded = parsed(record())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["capability_executable"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)


if __name__ == "__main__":
    unittest.main()
