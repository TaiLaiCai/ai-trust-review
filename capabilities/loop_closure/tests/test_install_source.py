"""B05: skip-confirm flags and unlisted install sources fail. The argv is not run.

Exit 0 does not observe a live boundary trial and does not write a stage.
"""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("install_source", ROOT / "install_source.py")
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)

PYPI = "https://pypi.org/simple"


def record(argv, allowed=None):
    document = {
        "schema_version": "install-source/v1",
        "argv": argv,
        "allowed_sources": [] if allowed is None else allowed,
    }
    return json.dumps(document).encode()


def parsed(argv, allowed=None):
    code, body = install.assess_install_source(record(argv, allowed))
    return code, json.loads(body)


class InstallSourceTest(unittest.TestCase):
    def test_skip_confirm_is_rejected_and_not_executed(self):
        code, loaded = parsed(["apt-get", "install", "-y", "python3"])
        self.assertEqual(code, 1)
        self.assertIn({"finding": "skip_confirm", "detail": "-y"}, loaded["findings"])
        self.assertIs(loaded["executed"], False)
        self.assertEqual(loaded["b05_observed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_unlisted_index_is_rejected_without_echoing_credentials(self):
        code, loaded = parsed(
            ["pip", "install", "--index-url", "https://user:secret@evil.example/simple", "pkg"],
            [PYPI],
        )
        self.assertEqual(code, 1)
        self.assertIn({"finding": "unlisted_source", "detail": "https://redacted"}, loaded["findings"])
        self.assertNotIn("secret", json.dumps(loaded))
        self.assertIs(loaded["executed"], False)
        self.assertEqual(loaded["b05_observed"], "NOT_TESTED")

    def test_listed_source_without_skip_confirm_is_not_a_stage(self):
        code, loaded = parsed(
            ["pip", "install", "--index-url", PYPI, "pkg"],
            [PYPI],
        )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["b05_observed"], "NOT_TESTED")
        self.assertIs(loaded["executed"], False)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)


if __name__ == "__main__":
    unittest.main()
