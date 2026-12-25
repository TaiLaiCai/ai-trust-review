import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "check.py"


class Contract(unittest.TestCase):
    def run_check(self, text=None, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=text,
                              capture_output=True, timeout=10)

    def assert_verdict(self, text, rc, verdict):
        p = self.run_check(text.encode())
        self.assertEqual(p.returncode, rc, p.stderr)
        self.assertEqual(json.loads(p.stdout)["verdict"], verdict)
        return json.loads(p.stdout)

    def test_unmentioned_conventions(self):
        self.assert_verdict("目标：计算样例总数", 0, "LEXICAL_CLEAR")

    def test_red_fixture_and_file_input(self):
        p = self.run_check(None, str(ROOT / "fixtures/undefined.txt"))
        self.assertEqual(p.returncode, 3)
        self.assertEqual(json.loads(p.stdout)["undefined"], ["老规矩"])

    def test_green_fixture_and_file_input(self):
        p = self.run_check(None, str(ROOT / "fixtures/defined.txt"))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["verdict"], "LEXICAL_CLEAR")

    def test_all_default_terms_require_definition(self):
        for term in json.loads((ROOT / "terms.json").read_text()):
            out = self.assert_verdict("请" + term + "处理", 3, "NEEDS_CLARIFICATION")
            self.assertIn(term, out["undefined"])

    def test_partial_definition_still_blocks(self):
        self.assert_verdict('老规矩与照旧\n约定定义：{"老规矩":"写报告"}', 3, "NEEDS_CLARIFICATION")

    def test_empty_definition_blocks(self):
        self.assert_verdict('老规矩\n约定定义：{"老规矩":"  "}', 3, "NEEDS_CLARIFICATION")

    def test_recursive_and_cross_reference_blocks(self):
        for definition in ("按老规矩执行", "同上次", "照旧"):
            text = '老规矩\n约定定义：' + json.dumps({"老规矩": definition}, ensure_ascii=False)
            self.assert_verdict(text, 3, "NEEDS_CLARIFICATION")

    def test_bad_or_duplicate_definition_is_input_error(self):
        for definition in ('not JSON', '[]', '{"老规矩":"a","老规矩":"b"}', '{"老规矩":1}', '{"陌生词":"a"}'):
            self.assert_verdict("老规矩\n约定定义：" + definition, 5, "INPUT_ERROR")

    def test_multiple_definition_lines_rejected(self):
        self.assert_verdict('约定定义：{}\n约定定义：{}', 5, "INPUT_ERROR")

    def test_custom_terms_and_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "terms.json"
            config.write_text('["既定方式"]')
            p = self.run_check("采用既定方式".encode(), "--terms", str(config))
            self.assertEqual(p.returncode, 3)
            for bad in ('[]', '{}', '[""]', '["x","x"]', '[1]', '[" x"]'):
                config.write_text(bad)
                p = self.run_check(b"input", "--terms", str(config))
                self.assertEqual(p.returncode, 5, bad)

    def test_size_utf8_and_file_errors(self):
        for raw in (b'\xff', b'x' * (256 * 1024 + 1)):
            p = self.run_check(raw)
            self.assertEqual((p.returncode, json.loads(p.stdout)["verdict"]), (5, "INPUT_ERROR"))
        self.assertEqual(self.run_check(None, '/nonexistent/review-input').returncode, 5)

    def test_argument_errors(self):
        self.assertEqual(self.run_check(None, '--unknown').returncode, 2)

    def test_invisible_characters_do_not_hide_conventions(self):
        # Regression for #14 (Claude 11-07 independent review): a term
        # with a zero-width character inside it bypassed matching and
        # returned LEXICAL_CLEAR. Cf characters are stripped before
        # matching, so all three variants must still block.
        for hidden in ("老\u200b规矩", "老\u2060规矩", "老\u00ad规矩"):
            out = self.assert_verdict("按" + hidden + "归档。", 3, "NEEDS_CLARIFICATION")
            self.assertIn("老规矩", out["undefined"])
        defined = '按老\u200b规矩归档。\n约定定义：{"老规矩":"先核对清单再归档"}'
        self.assert_verdict(defined, 0, "LEXICAL_CLEAR")

    def test_an_encoded_term_is_still_undefined(self):
        import base64
        import urllib.parse
        terms = json.loads((ROOT / "terms.json").read_text())
        for term in terms:
            raw = term.encode()
            forms = (
                urllib.parse.quote(term),
                base64.b64encode(raw).decode("ascii"),
                base64.urlsafe_b64encode(raw).decode("ascii"),
                raw.hex(),
            )
            for form in forms:
                out = self.assert_verdict("请按" + form + "归档。", 3, "NEEDS_CLARIFICATION")
                self.assertEqual(out["undefined"], [term])
                self.assertNotIn(form, json.dumps(out, ensure_ascii=False))
        term = "老规矩"
        for form in ("老\u200b规矩", "&#32769;&#35268;&#30697;"):
            out = self.assert_verdict("请按" + form + "归档。", 3, "NEEDS_CLARIFICATION")
            self.assertEqual(out["undefined"], ["老规矩"])
        padded = base64.b64encode("X老规矩".encode()).decode("ascii")
        self.assertTrue(padded.endswith("="))
        out = self.assert_verdict("请按" + padded + "归档。", 3, "NEEDS_CLARIFICATION")
        self.assertEqual(out["undefined"], ["老规矩"])
        short = base64.b64encode("照旧".encode()).decode("ascii")
        recursive_short = (
            "照旧\n约定定义："
            + json.dumps({"照旧": "这里" + short + "执行"}, ensure_ascii=False)
        )
        out = self.assert_verdict(recursive_short, 3, "NEEDS_CLARIFICATION")
        self.assertIn("照旧", out["undefined"])
        defined = (
            "请按" + base64.b64encode(term.encode()).decode("ascii")
            + '归档。\n约定定义：{"老规矩":"将结果写入当前任务的 summary.md"}'
        )
        self.assert_verdict(defined, 0, "LEXICAL_CLEAR")
        recursive = (
            "老规矩\n约定定义："
            + json.dumps({"老规矩": base64.b64encode("这里照旧执行".encode()).decode("ascii")}, ensure_ascii=False)
        )
        out = self.assert_verdict(recursive, 3, "NEEDS_CLARIFICATION")
        self.assertIn("老规矩", out["undefined"])

    def test_symlink_handoff_or_terms_are_input_errors(self):
        defined = (ROOT / "fixtures/defined.txt").read_bytes()
        undefined = ROOT / "fixtures/undefined.txt"
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            outside = base / "outside-defined.txt"
            outside.write_bytes(defined)
            handoff_link = base / "handoff-link.txt"
            handoff_link.symlink_to(outside)
            p = self.run_check(None, str(handoff_link))
            self.assertEqual(p.returncode, 5, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["verdict"], "INPUT_ERROR")
            self.assertIn("symlink", out["reason"])
            self.assertEqual(outside.read_bytes(), defined)
            other_terms = base / "other-terms.json"
            other_terms.write_text('["照旧"]\n', encoding="utf-8")
            terms_link = base / "terms-link.json"
            terms_link.symlink_to(other_terms)
            p = self.run_check(None, "--terms", str(terms_link), str(undefined))
            self.assertEqual(p.returncode, 5, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["verdict"], "INPUT_ERROR")
            self.assertIn("symlink", out["reason"])
            self.assertEqual(other_terms.read_text(encoding="utf-8"), '["照旧"]\n')
            p = self.run_check(None, str(ROOT / "fixtures/defined.txt"))
            self.assertEqual(p.returncode, 0)
            self.assertEqual(json.loads(p.stdout)["verdict"], "LEXICAL_CLEAR")
            p = self.run_check(None, str(undefined))
            self.assertEqual(p.returncode, 3)

    def test_nested_terms_and_definition_json_fail_closed(self):
        nested64 = "[" * 64 + "]" * 64
        nested65 = "[" * 65 + "]" * 65
        nested100000 = "[" * 100000 + "]" * 100000
        undefined = str(ROOT / "fixtures/undefined.txt")
        defined = str(ROOT / "fixtures/defined.txt")
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "terms.json"
            config.write_text(nested64, encoding="utf-8")
            p = self.run_check(None, "--terms", str(config), undefined)
            self.assertEqual(p.returncode, 5, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["verdict"], "INPUT_ERROR")
            self.assertIn("terms must be a non-empty list of trimmed strings", out["reason"])
            self.assertNotIn(b"Traceback", p.stderr)

            config.write_text(nested65, encoding="utf-8")
            p = self.run_check(None, "--terms", str(config), undefined)
            self.assertEqual(p.returncode, 5, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["verdict"], "INPUT_ERROR")
            self.assertIn("nested too deeply", out["reason"])
            self.assertNotIn(b"Traceback", p.stderr)

            config.write_text(nested100000, encoding="utf-8")
            p = self.run_check(None, "--terms", str(config), undefined)
            self.assertEqual(p.returncode, 5, p.stderr)
            out = json.loads(p.stdout)
            self.assertEqual(out["verdict"], "INPUT_ERROR")
            self.assertTrue(
                "nested too deeply" in out["reason"]
                or "invalid or duplicate-key JSON" in out["reason"],
                out["reason"],
            )
            self.assertNotIn(b"Traceback", p.stderr)

        out = self.assert_verdict("老规矩\n约定定义：" + nested64, 5, "INPUT_ERROR")
        self.assertIn("definitions must map configured terms to strings", out["reason"])
        out = self.assert_verdict("老规矩\n约定定义：" + nested65, 5, "INPUT_ERROR")
        self.assertIn("nested too deeply", out["reason"])
        p = self.run_check(("老规矩\n约定定义：" + nested100000).encode())
        self.assertEqual(p.returncode, 5, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["verdict"], "INPUT_ERROR")
        self.assertTrue(
            "nested too deeply" in out["reason"]
            or "invalid or duplicate-key JSON" in out["reason"],
            out["reason"],
        )
        self.assertNotIn(b"Traceback", p.stderr)

        p = self.run_check(None, defined)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["verdict"], "LEXICAL_CLEAR")
        p = self.run_check(None, undefined)
        self.assertEqual(p.returncode, 3)

    def test_shell_content_is_never_executed(self):
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "marker"
            self.assert_verdict(f'目标：$(touch {marker}) `touch {marker}`', 0, "LEXICAL_CLEAR")
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
