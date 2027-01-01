"""check_repository reads only last-component regular files.

A symlink or FIFO must fail closed. A FIFO must not wait for a writer.
Parent directories stay as found. This does not grant a stage.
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
SCRIPT = SCRIPTS / "check_repository.py"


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


def run_checker(root, timeout=3):
    return subprocess.run(
        [sys.executable, str(Path(root) / "scripts" / "check_repository.py")],
        capture_output=True,
        timeout=timeout,
        cwd=root,
    )


class CheckRepositoryRegularReadTest(unittest.TestCase):
    def test_regular_repository_still_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            capture_output=True,
            timeout=20,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

    def test_regular_file_bytes_are_unchanged(self):
        path = ROOT / "docs/standards/审查门槛.json"
        self.assertEqual(
            check_repository.read_regular_text(path),
            path.read_text(encoding="utf-8"),
        )

    def test_symlink_and_fifo_helpers_refuse(self):
        with tempfile.TemporaryDirectory() as directory:
            regular = Path(directory) / "policy.json"
            regular.write_text("{}", encoding="utf-8")
            link = Path(directory) / "policy-link.json"
            link.symlink_to(regular)
            with self.assertRaises(AssertionError) as caught:
                check_repository.read_regular_text(link)
            self.assertIn("refusing symlink path", str(caught.exception))
            fifo = Path(directory) / "policy-fifo.json"
            os.mkfifo(fifo)
            holder = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
            try:
                with self.assertRaises(AssertionError) as caught:
                    check_repository.read_regular_text(fifo)
                self.assertIn("path must be a regular file", str(caught.exception))
            finally:
                os.close(holder)
            parent = Path(directory) / "parent-real"
            parent.mkdir()
            nested = parent / "policy.json"
            nested.write_text("{}", encoding="utf-8")
            alias = Path(directory) / "parent-link"
            alias.symlink_to(parent)
            self.assertEqual(check_repository.read_regular_text(alias / "policy.json"), "{}")

    def test_fifo_standards_json_exits_without_hanging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            path = root / "docs/standards/审查门槛.json"
            path.unlink()
            os.mkfifo(path)
            holder = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            try:
                proc = run_checker(root, timeout=3)
            finally:
                os.close(holder)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"path must be a regular file", proc.stderr)

    def test_symlink_feature_map_and_standards_json_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            feature = root / "capabilities/loop_closure/feature-map.json"
            original = feature.read_bytes()
            outside = Path(directory) / "outside-feature-map.json"
            outside.write_bytes(original)
            feature.unlink()
            feature.symlink_to(outside)
            proc = run_checker(root, timeout=8)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(
                b"refusing symlink path" in proc.stderr
                or b"refusing symlink link target" in proc.stderr,
                proc.stderr,
            )
            self.assertEqual(outside.read_bytes(), original)
            feature.unlink()
            feature.write_bytes(original)

            policy = root / "docs/standards/审查门槛.json"
            original = policy.read_bytes()
            outside_policy = Path(directory) / "outside-policy.json"
            outside_policy.write_bytes(original)
            policy.unlink()
            policy.symlink_to(outside_policy)
            proc = run_checker(root, timeout=8)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"refusing symlink path", proc.stderr)
            self.assertEqual(outside_policy.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
