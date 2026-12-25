"""Sibling loader files must be regular files. A FIFO must not hang import."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
TIMEOUT = 3

CLIS = {
    "tool_split.py": ["--capability", "x", "--cli-name", "true"],
    "rounds.py": ["--record", "missing.json"],
    "ticket.py": ["--ticket", "missing.json"],
    "soul_readback.py": ["--record", "missing.json"],
    "skill_binding.py": ["--record", "missing.json", "--root", "."],
    "install_source.py": ["--record", "missing.json"],
    "embedded.py": ["--record", "missing.json"],
    "decisions.py": ["--previous", "-", "--current", "missing.json"],
    "business_dimensions.py": ["--record", "missing.json"],
}

FIFO_CASES = (
    ("tool_split.py", "detect.py"),
    ("tool_split.py", "map_coverage.py"),
    ("rounds.py", "detect.py"),
    ("rounds.py", "soul_readback.py"),
    ("ticket.py", "ticket_tree.py"),
    ("ticket.py", "registry.py"),
    ("decisions.py", "rounds.py"),
    ("soul_readback.py", "map_coverage.py"),
    ("skill_binding.py", "detect.py"),
    ("install_source.py", "map_coverage.py"),
    ("embedded.py", "detect.py"),
    ("business_dimensions.py", "skill_binding.py"),
)


def copy_loop(tmp):
    dest = Path(tmp) / "loop_closure"
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    return dest


def run_cli(script, args, timeout=TIMEOUT):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        timeout=timeout,
        cwd=REPO,
    )


class LoaderFileTest(unittest.TestCase):
    def test_regular_siblings_still_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = copy_loop(tmp)
            completed = run_cli(dest / "tool_split.py", CLIS["tool_split.py"])
            self.assertEqual(completed.returncode, 0, completed.stderr)
            parsed = json.loads(completed.stdout)
            self.assertEqual(parsed["result"], "NO_REGRESSION")
            self.assertEqual(parsed["capability_executable"], "NOT_TESTED")
            self.assertEqual(completed.stderr, b"")

    def test_fifo_loader_files_exit_five_without_hanging(self):
        for script, fifo_name in FIFO_CASES:
            with self.subTest(script=script, fifo=fifo_name):
                with tempfile.TemporaryDirectory() as tmp:
                    dest = copy_loop(tmp)
                    target = dest / fifo_name
                    target.unlink()
                    os.mkfifo(target)
                    completed = run_cli(dest / script, CLIS[script])
                    parsed = json.loads(completed.stdout)
                    self.assertEqual(completed.returncode, 5)
                    self.assertEqual(parsed["result"], "INPUT_ERROR")
                    self.assertIn("regular file", parsed["reason"])
                    self.assertEqual(completed.stderr, b"")
                    self.assertNotIn(b"Traceback", completed.stderr)

    def test_symlink_loader_files_exit_five(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = copy_loop(tmp)
            real = dest / "detect.py.real"
            (dest / "detect.py").rename(real)
            (dest / "detect.py").symlink_to(real.name)
            completed = run_cli(dest / "tool_split.py", CLIS["tool_split.py"])
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 5)
            self.assertEqual(parsed["result"], "INPUT_ERROR")
            self.assertIn("symlink", parsed["reason"])
            self.assertEqual(completed.stderr, b"")
            self.assertTrue(real.is_file())

    def test_map_assess_fifo_dimensions_exits_five(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = copy_loop(tmp)
            target = dest / "business_dimensions.py"
            target.unlink()
            os.mkfifo(target)
            script = r"""
import hashlib, importlib.util, json, sys
spec = importlib.util.spec_from_file_location("map_coverage", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
raw = json.dumps({
    "schema_version": "loop-map/v1",
    "author": "author",
    "verifier": "verifier",
    "steps": [{
        "id": "s1",
        "command": "true",
        "expected": "ok",
        "measured_source": "missing.txt " + ("a" * 64),
    }],
}, sort_keys=True).encode()
digest = hashlib.sha256(raw).hexdigest()
receipt = json.dumps({
    "schema_version": "loop-map-receipt/v1",
    "map_sha256": digest,
    "steps": [{"id": "s1"}],
}, sort_keys=True).encode()
code, body = module.assess_map(raw, receipt, digest)
sys.stdout.buffer.write(body)
raise SystemExit(code)
"""
            completed = subprocess.run(
                [sys.executable, "-c", script, str(dest / "map_coverage.py")],
                capture_output=True,
                timeout=TIMEOUT,
                cwd=REPO,
            )
            parsed = json.loads(completed.stdout)
            self.assertEqual(completed.returncode, 5)
            self.assertEqual(parsed["result"], "INPUT_ERROR")
            self.assertIn("regular file", parsed["reason"])
            self.assertEqual(completed.stderr, b"")


if __name__ == "__main__":
    unittest.main()
