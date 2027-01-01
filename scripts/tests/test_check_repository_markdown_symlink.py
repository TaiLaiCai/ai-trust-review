"""check_repository refuses markdown link targets whose last component is a symlink.

A same-bytes symlink, including one that points outside the copied tree, must
fail closed. A FIFO target must not hang. Exit 0 is not a stage change.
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


class CheckRepositoryMarkdownSymlinkTest(unittest.TestCase):
    def test_ordinary_repository_still_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_repository.py")],
            capture_output=True,
            timeout=20,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

    def test_markdown_link_target_symlink_and_fifo_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            target = root / ".github" / "CODEOWNERS"
            original = target.read_bytes()
            outside = Path(directory) / "outside-CODEOWNERS"
            outside.write_bytes(original)
            target.unlink()
            target.symlink_to(outside)
            proc = run_checker(root)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"refusing symlink link target", proc.stderr)
            self.assertEqual(outside.read_bytes(), original)
            target.unlink()
            target.write_bytes(original)

            target.unlink()
            os.mkfifo(target)
            holder = os.open(target, os.O_RDWR | os.O_NONBLOCK)
            try:
                proc = run_checker(root, timeout=3)
            finally:
                os.close(holder)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"missing .github/CODEOWNERS", proc.stderr)


if __name__ == "__main__":
    unittest.main()
