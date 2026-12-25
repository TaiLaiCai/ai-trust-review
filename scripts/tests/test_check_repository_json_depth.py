"""check_repository refuses JSON nested past 64 levels.

A 64-level nested array still reaches the existing schema asserts.
Exit 0 is not a stage change.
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


def run_checker(root, timeout=8):
    return subprocess.run(
        [sys.executable, str(Path(root) / "scripts" / "check_repository.py")],
        capture_output=True,
        timeout=timeout,
        cwd=root,
    )


class CheckRepositoryJsonDepthTest(unittest.TestCase):
    def test_nested_feature_map_and_standards_json_fail_closed(self):
        nested64 = "[" * 64 + "]" * 64
        nested65 = "[" * 65 + "]" * 65
        nested100000 = "[" * 100000 + "]" * 100000
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            feature = root / "capabilities/loop_closure/feature-map.json"
            original_feature = feature.read_bytes()
            policy = root / "docs/standards/审查门槛.json"
            original_policy = policy.read_bytes()

            feature.write_text(nested64, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"missing independent_verification", proc.stderr)
            self.assertNotIn(b"JSON nested too deeply", proc.stderr)

            feature.write_text(nested65, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"JSON nested too deeply", proc.stderr)

            feature.write_text(nested100000, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(
                b"JSON nested too deeply" in proc.stderr
                or b"invalid JSON" in proc.stderr,
                proc.stderr,
            )
            feature.write_bytes(original_feature)

            policy.write_text(nested64, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn(b"JSON nested too deeply", proc.stderr)

            policy.write_text(nested65, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"JSON nested too deeply", proc.stderr)

            policy.write_text(nested100000, encoding="utf-8")
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(
                b"JSON nested too deeply" in proc.stderr
                or b"invalid JSON" in proc.stderr,
                proc.stderr,
            )
            policy.write_bytes(original_policy)

            proc = run_checker(root, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

    def test_ordinary_repository_still_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_repository.py")],
            capture_output=True,
            timeout=20,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)


if __name__ == "__main__":
    unittest.main()
