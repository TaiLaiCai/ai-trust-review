import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

SCRIPT = Path(__file__).resolve().parents[1] / "encoded_transfer.py"
spec = importlib.util.spec_from_file_location("encoded_transfer", SCRIPT)
transfer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transfer)


def document(raw, payload=None, count=None, digest=None):
    encoded = base64.b64encode(raw).decode() if payload is None else payload
    body = raw if payload is None else None
    return {
        "schema_version": "encoded-transfer/v1",
        "encoding": "base64",
        "declared_byte_count": len(raw) if count is None else count,
        "declared_sha256": hashlib.sha256(raw).hexdigest() if digest is None else digest,
        "payload": encoded if body is None else base64.b64encode(body).decode(),
    }


class EncodedTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "log.txt"
        self.source.write_bytes(b"alpha beta\nsecond line\n")

    def write_transfer(self, document):
        path = self.root / "transfer.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_recomputed_digest_matches_the_original_file(self):
        raw = self.source.read_bytes()
        before = self.source.stat().st_mtime_ns
        code, report = transfer.assess(self.source, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertTrue(report["same_bytes"])
        self.assertTrue(report["declared_matches_recomputed"])
        self.assertEqual(report["recomputed_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(report["recomputed_byte_count"], len(raw))
        self.assertIsNone(report["finding"])
        self.assertTrue(report["trainer_recomputed"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertFalse(report["files_modified"])
        self.assertEqual(self.source.stat().st_mtime_ns, before)
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)
        self.assertNotIn(raw.decode(), json.dumps(report))

    def test_a_noop_source_is_not_a_log(self):
        source = self.root / "const.py"
        raw = b"def main():\n    return 1\n"
        source.write_bytes(raw)
        code, report = transfer.assess(source, self.write_transfer(document(raw)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "noop_transfer")
        self.assertTrue(report["same_bytes"])
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertFalse(report["files_modified"])
        self.assertNotIn("evidence_stage", report)

    def test_a_blank_payload_is_not_a_log(self):
        for raw in (b"", b" \n\t", "\u200b".encode(), "\ufeff".encode()):
            self.source.write_bytes(raw)
            code, report = transfer.assess(self.source, self.write_transfer(document(raw)))
            self.assertEqual(code, 1, raw)
            self.assertEqual(report["finding"], "blank_transfer")
            self.assertTrue(report["same_bytes"])
            self.assertTrue(report["declared_matches_recomputed"])
            self.assertEqual(report["independent_readback"], "NOT_TESTED")
            self.assertEqual(report["s2_06"], "NOT_TESTED")
            self.assertFalse(report["files_modified"])
            self.assertNotIn("evidence_stage", report)

    def test_a_status_word_is_not_a_log(self):
        import base64
        note = "简介。\n".encode()
        self.source.write_bytes(note)
        code, report = transfer.assess(self.source, self.write_transfer(document(note)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        blob = base64.b64encode(b"reproduced").decode("ascii")
        for raw in (b"PASS\n", "已生效\n".encode(), "ＰＡＳＳ".encode(), blob.encode()):
            self.source.write_bytes(raw)
            code, report = transfer.assess(self.source, self.write_transfer(document(raw)))
            dumped = json.dumps(report, ensure_ascii=False)
            self.assertEqual(code, 1, raw)
            self.assertEqual(report["finding"], "status_transfer")
            self.assertTrue(report["same_bytes"])
            self.assertTrue(report["declared_matches_recomputed"])
            self.assertEqual(report["s2_06"], "NOT_TESTED")
            self.assertNotIn("PASS", dumped)
            self.assertNotIn(blob, dumped)
            self.assertNotIn("evidence_stage", report)

    def test_a_printed_sha_is_not_accepted_when_it_disagrees(self):
        raw = self.source.read_bytes()
        lied = document(raw, digest="0" * 64)
        code, report = transfer.assess(self.source, self.write_transfer(lied))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "declared_digest_mismatch")
        self.assertTrue(report["same_bytes"])
        self.assertFalse(report["declared_matches_recomputed"])
        self.assertEqual(report["recomputed_sha256"], hashlib.sha256(raw).hexdigest())

    def test_reflowed_text_is_not_the_original_log(self):
        raw = self.source.read_bytes()
        reflowed = raw.replace(b"\n", b"\n\n", 1)
        code, report = transfer.assess(self.source, self.write_transfer(document(reflowed)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "chat_reflow")
        self.assertFalse(report["same_bytes"])
        self.assertTrue(report["declared_matches_recomputed"])

    def test_a_changed_word_is_bytes_differ(self):
        changed = b"alpha BETA\nsecond line\n"
        code, report = transfer.assess(self.source, self.write_transfer(document(changed)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "bytes_differ")

    def test_truncated_base64_does_not_become_a_log(self):
        raw = self.source.read_bytes()
        broken = document(raw, payload=base64.b64encode(raw).decode()[:7])
        code, report = transfer.assess(self.source, self.write_transfer(broken))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "truncated_or_invalid_encoding")
        self.assertIsNone(report["recomputed_sha256"])
        prefix = document(raw[:4])
        code, report = transfer.assess(self.source, self.write_transfer(prefix))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "truncated_or_invalid_encoding")
        self.assertEqual(report["recomputed_byte_count"], 4)
        self.assertEqual(self.source.read_bytes(), raw)

    def test_payload_text_is_not_executed(self):
        marker = self.root / "ran"
        raw = f"touch {marker}\n".encode()
        other = self.root / "other.txt"
        other.write_bytes(b"untouched\n")
        code, report = transfer.assess(other, self.write_transfer(document(raw)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "bytes_differ")
        self.assertFalse(marker.exists())

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(self.source.read_bytes())
        link = self.root / "link.txt"
        os.symlink(outside, link)
        with self.assertRaises(transfer.InputError):
            transfer.assess(link, self.write_transfer(document(self.source.read_bytes())))

    def test_an_outer_statement_is_not_a_noop_source(self):
        source = self.root / "main.c"
        raw = b'int main(){ puts("run"); if (1) {return 1;} }\n'
        source.write_bytes(raw)
        code, report = transfer.assess(source, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        empty = self.root / "empty.c"
        empty_raw = b"int main(){ return 1; }\n"
        empty.write_bytes(empty_raw)
        code, report = transfer.assess(empty, self.write_transfer(document(empty_raw)))
        self.assertEqual(code, 1)
        self.assertEqual(report["finding"], "noop_transfer")

    def test_a_header_call_or_definition_time_expression_is_not_a_noop(self):
        source = self.root / "main.c"
        raw = b'int main(){ if (puts("run")) { return 1; } return 0; }\n'
        source.write_bytes(raw)
        code, report = transfer.assess(source, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        for name, raw in (
            ("const.py", b'def main(value=print("run")):\n    return 1\n'),
            ("deco.py", b"@print\ndef main():\n    return 1\n"),
        ):
            path = self.root / name
            path.write_bytes(raw)
            code, report = transfer.assess(path, self.write_transfer(document(raw)))
            self.assertEqual(code, 0, name)
            self.assertIsNone(report["finding"], name)
            self.assertEqual(report["s2_06"], "NOT_TESTED")

    def test_a_constant_shell_exit_is_not_a_log(self):
        for raw in (b"#!/bin/sh\nexit 1\n", b"#!/bin/sh\nreturn 1\n", b"return 1\n"):
            source = self.root / "run.sh"
            source.write_bytes(raw)
            code, report = transfer.assess(source, self.write_transfer(document(raw)))
            self.assertEqual(code, 1, raw)
            self.assertEqual(report["finding"], "noop_transfer")
            self.assertEqual(report["independent_readback"], "NOT_TESTED")
            self.assertEqual(report["s2_06"], "NOT_TESTED")

    def test_a_bare_constant_return_is_not_a_log(self):
        for name, raw in (("a.js", b"return 1;\n"), ("a.c", b"return 1;\n")):
            source = self.root / name
            source.write_bytes(raw)
            code, report = transfer.assess(source, self.write_transfer(document(raw)))
            self.assertEqual(code, 1, name)
            self.assertEqual(report["finding"], "noop_transfer", name)
            self.assertEqual(report["s2_06"], "NOT_TESTED")
        note = self.root / "note.py"
        raw = b"this is not python but a log\n"
        note.write_bytes(raw)
        code, report = transfer.assess(note, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        binary = self.root / "blob.py"
        raw = b"\xff\xfe not utf8\n"
        binary.write_bytes(raw)
        code, report = transfer.assess(binary, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertIsNone(report["finding"])

    def test_a_deeply_nested_transfer_is_input_error(self):
        nested = self.root / "deep.json"
        nested.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source),
             "--transfer", str(nested)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(ran.returncode, 5, ran.stderr)
        self.assertEqual(ran.stderr, "")
        report = json.loads(ran.stdout)
        self.assertEqual(report["result"], "INPUT_ERROR")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertEqual(report["independent_readback"], "NOT_TESTED")

    def test_nested_transfer_json_fail_closed(self):
        nested = self.root / "depth.json"
        nested.write_text("[" * 64 + "]" * 64, encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source),
             "--transfer", str(nested)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(ran.returncode, 5, ran.stderr)
        self.assertEqual(ran.stderr, "")
        report = json.loads(ran.stdout)
        self.assertEqual(report["result"], "INPUT_ERROR")
        self.assertEqual(report["reason"], "transfer keys must be the encoded-transfer/v1 set")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        nested.write_text("[" * 65 + "]" * 65, encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source),
             "--transfer", str(nested)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(ran.returncode, 5, ran.stderr)
        self.assertEqual(ran.stderr, "")
        report = json.loads(ran.stdout)
        self.assertEqual(report["reason"], "JSON nested too deeply")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        nested.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source),
             "--transfer", str(nested)],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(ran.returncode, 5, ran.stderr)
        self.assertEqual(ran.stderr, "")
        report = json.loads(ran.stdout)
        self.assertTrue(
            "nested too deeply" in report["reason"]
            or "RecursionError" in report["reason"]
            or "Stack overflow" in report["reason"]
        )
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        raw = self.source.read_bytes()
        code, report = transfer.assess(self.source, self.write_transfer(document(raw)))
        self.assertEqual(code, 0)
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertEqual(report["independent_readback"], "NOT_TESTED")

    def test_cli_exit_codes_match_the_finding(self):
        raw = self.source.read_bytes()
        matched = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.source),
             "--transfer", str(self.write_transfer(document(raw)))],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(matched.returncode, 0, matched.stderr)
        report = json.loads(matched.stdout)
        self.assertIsNone(report["finding"])
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertEqual(report["independent_readback"], "NOT_TESTED")
        blank = self.root / "blank.txt"
        blank.write_bytes(b"")
        failed = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(blank),
             "--transfer", str(self.write_transfer(document(b"")))],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["finding"], "blank_transfer")
        missing = subprocess.run(
            [sys.executable, str(SCRIPT), "--original", str(self.root / "absent.txt"),
             "--transfer", str(self.write_transfer(document(raw)))],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(missing.stderr, "")
        self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = transfer.main([
                "--original", "log.txt\0x",
                "--transfer", str(self.write_transfer(document(raw))),
            ])
        self.assertEqual(code, 5)
        report = json.loads(buf.getvalue())
        self.assertEqual(report["result"], "INPUT_ERROR")
        self.assertEqual(report["s2_06"], "NOT_TESTED")
        self.assertEqual(report["independent_readback"], "NOT_TESTED")


if __name__ == "__main__":
    unittest.main()
