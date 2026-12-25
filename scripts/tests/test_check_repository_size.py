"""check_repository refuses files larger than 256 KiB.

Exact 256 KiB still follows the original contract. Trailing spaces past
that limit must fail closed. Exit 0 is not a stage change.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import check_repository

ROOT = check_repository.ROOT
MAX_BYTES = 256 * 1024


def copy_repository(destination):
    destination = Path(destination)
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [name for name in dirs if name not in {".git", "__pycache__"}]
        relative = Path(root).relative_to(ROOT)
        target = destination if str(relative) == "." else destination / relative
        target.mkdir(parents=True, exist_ok=True)
        for name in files:
            if name == ".git":
                continue
            shutil.copy2(Path(root) / name, target / name)
    return destination


def run_checker(root, timeout=20):
    return subprocess.run(
        [sys.executable, str(Path(root) / "scripts" / "check_repository.py")],
        capture_output=True,
        timeout=timeout,
        cwd=root,
    )


class CheckRepositorySizeTest(unittest.TestCase):
    def test_oversized_feature_map_and_readme_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            proc = run_checker(root)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

            feature = root / "capabilities/loop_closure/feature-map.json"
            original_feature = feature.read_bytes()
            feature.write_bytes(original_feature + b" " * (MAX_BYTES - len(original_feature)))
            proc = run_checker(root)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

            feature.write_bytes(
                original_feature + b" " * (MAX_BYTES + 64 - len(original_feature))
            )
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"exceeds 256 KiB", proc.stderr)
            feature.write_bytes(original_feature)

            readme = root / "README.md"
            original_readme = readme.read_bytes()
            readme.write_bytes(
                original_readme + b" " * (MAX_BYTES + 64 - len(original_readme))
            )
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"exceeds 256 KiB", proc.stderr)
