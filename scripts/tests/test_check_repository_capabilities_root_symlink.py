"""check_repository refuses a capabilities/ root that is a directory symlink.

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


class CheckRepositoryCapabilitiesRootSymlinkTest(unittest.TestCase):
    def test_ordinary_repository_still_passes(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_repository.py")],
            capture_output=True,
            timeout=20,
            cwd=ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"runtime trust review NOT_TESTED", proc.stdout)

    def test_capabilities_root_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = copy_repository(directory)
            ordinary = run_checker(root)
            self.assertEqual(ordinary.returncode, 0, ordinary.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", ordinary.stdout)

            caps = root / "capabilities"
            stash = root / "_stash_capabilities"
            shutil.move(str(caps), str(stash))
            caps.symlink_to(stash.name)
            same_tree = run_checker(root)
            self.assertNotEqual(same_tree.returncode, 0)
            self.assertIn(b"refusing symlink capabilities directory", same_tree.stderr)
            self.assertTrue((stash / "loop_closure" / "README.md").is_file())

            caps.unlink()
            outside = Path(directory) / "outside_capabilities"
            shutil.copytree(stash, outside)
            caps.symlink_to(outside)
            outside_link = run_checker(root)
            self.assertNotEqual(outside_link.returncode, 0)
            self.assertIn(b"refusing symlink capabilities directory", outside_link.stderr)
            self.assertTrue((outside / "loop_closure" / "README.md").is_file())

            caps.unlink()
            shutil.move(str(stash), str(caps))
            restored = run_checker(root)
            self.assertEqual(restored.returncode, 0, restored.stderr.decode())
            self.assertIn(b"runtime trust review NOT_TESTED", restored.stdout)


if __name__ == "__main__":
    unittest.main()
