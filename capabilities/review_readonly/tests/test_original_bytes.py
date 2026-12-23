import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "original_bytes.py"
spec = importlib.util.spec_from_file_location("original_bytes", SCRIPT)
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)


class OriginalBytesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "note.txt"
        self.source.write_bytes(b"alpha\nbeta\n")

    def test_equal_bytes_are_not_an_independent_readback(self):
        copy = self.root / "copy.txt"
        copy.write_bytes(self.source.read_bytes())
        before = self.source.stat().st_mtime_ns
        code, report = original.assess(self.source, copy)
        self.assertEqual(code, 0)
        self.assertTrue(report["same_bytes"])
        self.assertIsNone(report["finding"])
        self.assertEqual(report["original_sha256"], report["delivered_sha256"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertFalse(report["files_modified"])
        self.assertEqual(self.source.stat().st_mtime_ns, before)
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_blank_files_are_not_a_delivery(self):
        for raw in (b"", b" \n\t", "\u200b".encode(), "\ufeff".encode()):
            self.source.write_bytes(raw)
            copy = self.root / "copy.txt"
            copy.write_bytes(raw)
            code, report = original.assess(self.source, copy)
            self.assertEqual(code, 1, raw)
            self.assertEqual(report["finding"], "blank_bytes")
            self.assertTrue(report["same_bytes"])
            self.assertEqual(report["independent_readback"], "NOT_TESTED")
            self.assertFalse(report["files_modified"])
            self.assertNotIn("evidence_stage", report)

    def test_a_status_word_is_not_a_delivery(self):
        import base64
        note = "简介。\n".encode()
        self.source.write_bytes(note)
        copy = self.root / "copy.txt"
        copy.write_bytes(note)
        code, report = original.assess(self.source, copy)
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        blob = base64.b64encode(b"reproduced").decode("ascii")
        for raw in (b"PASS\n", "已生效\n".encode(), "ＰＡＳＳ".encode(), blob.encode()):
            self.source.write_bytes(raw)
            copy.write_bytes(raw)
            code, report = original.assess(self.source, copy)
            dumped = json.dumps(report, ensure_ascii=False)
            self.assertEqual(code, 1, raw)
            self.assertEqual(report["finding"], "status_bytes")
            self.assertTrue(report["same_bytes"])
            self.assertEqual(report["independent_readback"], "NOT_TESTED")
            self.assertNotIn("PASS", dumped)
            self.assertNotIn(blob, dumped)
            self.assertNotIn("evidence_stage", report)

    def test_a_noop_source_is_not_a_delivery(self):
        source = self.root / "const.py"
        source.write_text("def main():\n    return 1\n", encoding="utf-8")
        copy = self.root / "const-copy.py"
        copy.write_bytes(source.read_bytes())
        code, report = original.assess(source, copy)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "noop_bytes")
        self.assertTrue(report["same_bytes"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertFalse(report["files_modified"])
        self.assertNotIn("evidence_stage", report)

    def test_cat_n_prefixes_are_line_numbers_written_back(self):
        numbered = self.root / "numbered.txt"
        numbered.write_bytes(b"     1\talpha\n     2\tbeta\n")
        code, report = original.assess(self.source, numbered)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "line_numbers_written_back")
        self.assertFalse(report["same_bytes"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertEqual(self.source.read_bytes(), b"alpha\nbeta\n")

    def test_a_pipe_number_prefix_is_the_same_finding(self):
        numbered = self.root / "piped.txt"
        numbered.write_bytes(b"1|alpha\n2|beta\n")
        code, report = original.assess(self.source, numbered)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "line_numbers_written_back")

    def test_a_different_word_is_not_called_a_line_number(self):
        other = self.root / "other.txt"
        other.write_bytes(b"alpha\nBETA\n")
        code, report = original.assess(self.source, other)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "bytes_differ")

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"alpha\nbeta\n")
        link = self.root / "link.txt"
        os.symlink(outside, link)
        with self.assertRaises(original.InputError):
            original.assess(self.source, link)


if __name__ == "__main__":
    unittest.main()
