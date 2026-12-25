"""check_repository refuses capability folders whose last component is a symlink.

A same-tree directory symlink, including one that points outside the copied
tree at the same relative depth, must fail closed. Exit 0 is not a stage change.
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


class CheckRepositoryDirSymlinkTest(unittest.TestCase):
    def test_ordinary_repository_still_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_repository.py")],
            capture_output=True,
            timeout=20,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

    def test_capability_directory_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            ordinary = run_checker(root)
            self.assertEqual(ordinary.returncode, 0, ordinary.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", ordinary.stdout)

            cap = root / "capabilities" / "loop_closure"
            stash = root / "capabilities" / "_stash_loop_closure"
            shutil.move(str(cap), str(stash))
            cap.symlink_to(stash.name)
            same_tree = run_checker(root)
            self.assertNotEqual(same_tree.returncode, 0)
            self.assertIn(b"refusing symlink capability directory", same_tree.stderr)
            self.assertTrue((stash / "README.md").is_file())

            cap.unlink()
            outside_parent = Path(directory) / "outside"
            outside_parent.mkdir()
            outside = outside_parent / "loop_closure"
            shutil.copytree(stash, outside)
            cap.symlink_to(outside)
            outside_link = run_checker(root)
            self.assertNotEqual(outside_link.returncode, 0)
            self.assertIn(b"refusing symlink capability directory", outside_link.stderr)
            self.assertTrue((outside / "README.md").is_file())

            cap.unlink()
            shutil.move(str(stash), str(cap))
            restored = run_checker(root)
            self.assertEqual(restored.returncode, 0, restored.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", restored.stdout)


if __name__ == "__main__":
    unittest.main()
