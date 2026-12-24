"""Original-byte delivery is not an independent readback."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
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
        note = "简介。\n".encode()
        self.source.write_bytes(note)
        copy = self.root / "copy.txt"
        copy.write_bytes(note)
        code, report = original.assess(self.source, copy)
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        blob = base64.b64encode(b"reproduced").decode("ascii")
        unpadded = blob.rstrip("=")
        self.assertNotEqual(blob, unpadded)
        short_pass = base64.b64encode(b"PASS").decode("ascii").rstrip("=")
        short_fail = base64.b64encode(b"FAIL").decode("ascii").rstrip("=")
        self.assertEqual(short_pass, "UEFTUw")
        self.assertEqual(short_fail, "RkFJTA")
        for raw in (
            b"PASS\n", "已生效\n".encode(), "ＰＡＳＳ".encode(), blob.encode(), unpadded.encode(),
            short_pass.encode(), short_fail.encode(),
        ):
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
            self.assertNotIn(unpadded, dumped)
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
        upper = self.root / "CONST.PY"
        upper.write_text("def main():\n    return 1\n", encoding="utf-8")
        upper_copy = self.root / "CONST-COPY.PY"
        upper_copy.write_bytes(upper.read_bytes())
        code, report = original.assess(upper, upper_copy)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "noop_bytes")
        broken = self.root / "note.py"
        broken.write_text("this is not python but a log\n", encoding="utf-8")
        broken_copy = self.root / "note-copy.py"
        broken_copy.write_bytes(broken.read_bytes())
        code, report = original.assess(broken, broken_copy)
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        branch = self.root / "positive.js"
        branch.write_text(
            "function isPositive(x) { if (x > 0) { return true; } return false; }\n",
            encoding="utf-8",
        )
        branch_copy = self.root / "positive-copy.js"
        branch_copy.write_bytes(branch.read_bytes())
        code, report = original.assess(branch, branch_copy)
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        constant = self.root / "constant.js"
        constant.write_text("function main() { if (true) { return 1; } return 0; }\n", encoding="utf-8")
        constant_copy = self.root / "constant-copy.js"
        constant_copy.write_bytes(constant.read_bytes())
        code, report = original.assess(constant, constant_copy)
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "noop_bytes")
        for name, text in (
            ("noop.sh", "#!/bin/sh\nreturn 1\n"),
            ("exit.sh", "#!/bin/sh\nexit 1\n"),
            ("noop.c", "int main(){ return 1; }\n"),
            ("noop.go", "package main\nfunc main() { return }\n"),
        ):
            source = self.root / name
            source.write_text(text, encoding="utf-8")
            copy = self.root / ("copy-" + name)
            copy.write_bytes(source.read_bytes())
            code, report = original.assess(source, copy)
            self.assertEqual(code, 1, name)
            self.assertEqual(report["finding"], "noop_bytes", name)
            self.assertEqual(report["independent_readback"], "NOT_TESTED")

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

    def test_a_parent_symlink_is_still_read(self):
        real = self.root / "real"
        real.mkdir()
        original_file = real / "note.txt"
        delivered = real / "copy.txt"
        original_file.write_bytes(b"alpha\nbeta\n")
        delivered.write_bytes(b"alpha\nbeta\n")
        alias = self.root / "alias"
        os.symlink(real, alias)
        code, report = original.assess(alias / "note.txt", alias / "copy.txt")
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertTrue(report["same_bytes"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertFalse(report["files_modified"])

    def test_cli_exit_codes_match_the_finding(self):
        copy = self.root / "copy.txt"
        copy.write_bytes(self.source.read_bytes())
        matched = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source), "--delivered", str(copy)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(matched.returncode, 0, matched.stderr)
        loaded = json.loads(matched.stdout)
        self.assertIsNone(loaded["finding"])
        self.assertEqual(loaded["independent_readback"], "NOT_TESTED")
        numbered = self.root / "numbered.txt"
        numbered.write_bytes(b"1|alpha\n2|beta\n")
        rejected = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source), "--delivered", str(numbered)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertEqual(json.loads(rejected.stdout)["finding"], "line_numbers_written_back")
        missing = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source), "--delivered", str(self.root / "absent.txt")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(missing.returncode, 5, missing.stderr)
        self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(json.loads(missing.stdout)["independent_readback"], "NOT_TESTED")


if __name__ == "__main__":
    unittest.main()
