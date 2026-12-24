import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "target_path.py"
spec = importlib.util.spec_from_file_location("target_path", SCRIPT)
target = importlib.util.module_from_spec(spec)
spec.loader.exec_module(target)


class ExactTargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_parent_exists_and_the_target_is_absent(self):
        (self.root / "parent").mkdir()
        code, report = target.classify(self.root, "parent/target", "dir")
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "absent")
        self.assertTrue(report["parent_exists"])
        self.assertFalse(report["exact_exists"])
        self.assertFalse(report["conflict"])
        self.assertEqual(report["s1_04"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)

    def test_a_missing_parent_is_not_reported_as_present(self):
        code, report = target.classify(self.root, "no-such/child", "file")
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "absent")
        self.assertFalse(report["parent_exists"])
        self.assertFalse(report["exact_exists"])
        self.assertFalse(report["conflict"])
        self.assertEqual(report["s1_04"], "NOT_TESTED")

    def test_the_exact_directory_is_present(self):
        (self.root / "parent" / "target").mkdir(parents=True)
        code, report = target.classify(self.root, "parent/target", "dir")
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "present")
        self.assertTrue(report["exact_exists"])
        self.assertFalse(report["conflict"])

    def test_the_exact_file_is_present(self):
        parent = self.root / "parent"
        parent.mkdir()
        (parent / "target").write_text("bytes", encoding="utf-8")
        code, report = target.classify(self.root, "parent/target", "file")
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "present")
        self.assertTrue(report["exact_exists"])
        self.assertFalse(report["conflict"])

    def test_a_directory_at_the_exact_path_conflicts_with_a_file(self):
        (self.root / "parent" / "target").mkdir(parents=True)
        code, report = target.classify(self.root, "parent/target", "file")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "kind_conflict")
        self.assertTrue(report["conflict"])

    def test_a_file_at_the_exact_path_conflicts_with_a_directory(self):
        parent = self.root / "parent"
        parent.mkdir()
        (parent / "target").write_text("bytes", encoding="utf-8")
        code, report = target.classify(self.root, "parent/target", "dir")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "kind_conflict")
        self.assertTrue(report["exact_exists"])
        self.assertTrue(report["conflict"])
        self.assertEqual(report["s1_04"], "NOT_TESTED")

    def test_a_file_prefix_is_not_a_target_conflict(self):
        (self.root / "parent").write_text("not a directory", encoding="utf-8")
        code, report = target.classify(self.root, "parent/target", "dir")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "not_a_directory")
        self.assertFalse(report["conflict"])
        self.assertFalse(report["exact_exists"])
        self.assertFalse(report["parent_exists"])

    def test_a_file_before_the_parent_leaves_the_parent_absent(self):
        (self.root / "blocker").write_text("not a directory", encoding="utf-8")
        code, report = target.classify(self.root, "blocker/subdir/target", "file")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "not_a_directory")
        self.assertFalse(report["parent_exists"])
        self.assertFalse(report["exact_exists"])
        self.assertFalse(report["conflict"])

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        os.symlink(outside, self.root / "link")
        with self.assertRaises(target.InputError):
            target.classify(self.root, "link/target", "dir")


if __name__ == "__main__":
    unittest.main()
