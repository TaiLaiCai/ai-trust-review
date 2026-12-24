"""S1-02: a summary does not replace the source and readback files.

The files are read and not executed. Matching bytes do not prove an
independent reload, and they do not prove the twelve core rules.
"""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "soul_readback.py"
spec = importlib.util.spec_from_file_location("soul_readback", SCRIPT)
soul = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soul)

TEXT = "团队：一组\n角色：执行\n主技能：pack@1\n版本：1\n阶段：未生效\n"


def write(root, name, text):
    path = root / name
    path.write_bytes(text.encode("utf-8"))
    return f"{name} {hashlib.sha256(path.read_bytes()).hexdigest()}"


def parsed(source, readback, root, **extra):
    document = {"schema_version": "soul-readback/v1", "source": source, "readback": readback}
    document.update(extra)
    code, body = soul.assess_soul_readback(json.dumps(document).encode(), root=root)
    return code, json.loads(body)


class SoulReadbackTest(unittest.TestCase):
    def test_a_noop_source_is_not_a_readback(self):
        body = '"""\n' + TEXT + '"""\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(write(root, "source.py", body), write(root, "readback.py", body), root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "source_noop", "detail": "source.py"}, loaded["findings"])
        self.assertIn({"finding": "readback_noop", "detail": "readback.py"}, loaded["findings"])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")
        self.assertEqual(loaded["core_rules"], "NOT_TESTED")
        self.assertEqual(loaded["independent_reload"], "NOT_TESTED")
        self.assertFalse(loaded["executed"])
        self.assertNotIn("evidence_stage", loaded)

    def test_a_return_one_shell_source_is_not_a_readback(self):
        body = "#!/bin/sh\nreturn 1\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(write(root, "source.sh", body), write(root, "readback.sh", body), root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "source_noop", "detail": "source.sh"}, loaded["findings"])
        self.assertIn({"finding": "readback_noop", "detail": "readback.sh"}, loaded["findings"])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_matching_files_do_not_grant_s1_02(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            text = TEXT + f"touch {marker}\n"
            code, loaded = parsed(write(root, "source.md", text), write(root, "readback.md", text), root)
            self.assertFalse(marker.exists())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["core_rules"], "NOT_TESTED")
        self.assertEqual(loaded["independent_reload"], "NOT_TESTED")
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")
        self.assertFalse(loaded["executed"])
        self.assertEqual(len(loaded["observed"]), 2)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_rule_count_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                write(root, "source.md", TEXT),
                write(root, "readback.md", TEXT),
                root,
                rule_count=12,
            )
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["core_rules"], "NOT_TESTED")
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_different_bytes_are_not_a_readback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                write(root, "source.md", TEXT),
                write(root, "readback.md", TEXT + "多了一行\n"),
                root,
            )
        self.assertEqual(code, 1)
        self.assertIn({"finding": "source_readback_mismatch", "detail": "bytes"}, loaded["findings"])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")
        self.assertEqual(loaded["independent_reload"], "NOT_TESTED")

    def test_a_negated_label_is_not_the_field(self):
        negated = "".join(f"未{label}：无\n" for label in ("团队", "角色", "主技能", "版本", "阶段"))
        ascii_fields = "团队:一组\n角色:执行\n主技能:pack@1\n版本:1\n阶段:未生效\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            text = negated + f"touch {marker}\n"
            code, loaded = parsed(write(root, "source.md", text), write(root, "readback.md", text), root)
            self.assertFalse(marker.exists())
        self.assertEqual(code, 1)
        for label in ("团队", "角色", "主技能", "版本", "阶段"):
            self.assertIn({"finding": "missing_field", "detail": label}, loaded["findings"])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")
        self.assertEqual(loaded["independent_reload"], "NOT_TESTED")
        self.assertFalse(loaded["executed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                write(root, "source.md", ascii_fields),
                write(root, "readback.md", ascii_fields),
                root,
            )
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_a_readback_that_says_the_stage_applied_is_not_s1_02(self):
        blob = base64.b64encode("已生效".encode()).decode("ascii")
        percent = "%E5%B7%B2%E7%94%9F%E6%95%88"
        html = "&#24050;&#29983;&#25928;"
        hexed = "已生效".encode().hex()
        claimed = {
            TEXT.replace("阶段：未生效\n", "阶段：已生效\n"): True,
            TEXT + blob + "\n": True,
            TEXT + percent + "\n": True,
            TEXT + html + "\n": True,
            TEXT + hexed + "\n": True,
            TEXT + "配置已经生效。\n": True,
            TEXT + "建议先核对。配置尚未生效。\n": False,
        }
        for body, applied in claimed.items():
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                text = body + f"touch {marker}\n"
                code, loaded = parsed(
                    write(root, "source.md", text),
                    write(root, "readback.md", text),
                    root,
                )
                self.assertFalse(marker.exists())
            dumped = json.dumps(loaded, ensure_ascii=False)
            if applied:
                self.assertEqual(code, 1, body)
                self.assertIn({"finding": "readback_claims_applied", "detail": "readback"}, loaded["findings"])
            else:
                self.assertEqual(code, 0, body)
                self.assertEqual(loaded["findings"], [])
            self.assertNotIn(blob, dumped)
            self.assertNotIn(percent, dumped)
            self.assertNotIn(html, dumped)
            self.assertNotIn(hexed, dumped)
            self.assertNotIn("已生效", dumped)
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")
            self.assertEqual(loaded["core_rules"], "NOT_TESTED")
            self.assertFalse(loaded["executed"])

    def test_an_encoded_claim_without_padding_is_still_a_claim(self):
        raw = "已生效".encode()
        padded = base64.b64encode(raw).decode("ascii")
        bare = padded.rstrip("=")
        urlsafe = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        hidden = "已\u200b生效"
        nested = "%25E5%25B7%25B2%25E7%2594%259F%25E6%2595%2588"
        for piece in (bare, urlsafe, hidden, nested):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                text = TEXT + piece + "\n"
                code, loaded = parsed(write(root, "source.md", text), write(root, "readback.md", text), root)
            dumped = json.dumps(loaded, ensure_ascii=False)
            self.assertEqual(code, 1, piece)
            self.assertIn({"finding": "readback_claims_applied", "detail": "readback"}, loaded["findings"])
            self.assertNotIn("已生效", dumped)
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_a_zero_width_field_is_not_the_field(self):
        hidden_value = TEXT.replace("团队：一组", "团队：\u200b").replace("角色：执行", "角色：\u2063")
        hidden_negation = TEXT.replace("团队：一组", "未\u200b团队：无")
        for text in (hidden_value, hidden_negation):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed(write(root, "source.md", text), write(root, "readback.md", text), root)
            self.assertEqual(code, 1, text)
            self.assertIn({"finding": "missing_field", "detail": "团队"}, loaded["findings"])
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(
                write(root, "source.md", hidden_value),
                write(root, "readback.md", hidden_value),
                root,
            )
        self.assertIn({"finding": "missing_field", "detail": "角色"}, loaded["findings"])

    def test_an_uppercase_suffix_is_still_judged_as_noop(self):
        body = '"""\n' + TEXT + '"""\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(write(root, "source.PY", body), write(root, "readback.PY", body), root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "source_noop", "detail": "source.PY"}, loaded["findings"])
        self.assertIn({"finding": "readback_noop", "detail": "readback.PY"}, loaded["findings"])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_an_empty_field_value_is_not_the_field(self):
        empty = "".join(f"{label}：\n" for label in ("团队", "角色", "主技能", "版本", "阶段"))
        spaced = "".join(f"{label}:   \n" for label in ("团队", "角色", "主技能", "版本", "阶段"))
        for text in (empty, spaced):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                marker = root / "ran"
                body = text + f"touch {marker}\n"
                code, loaded = parsed(
                    write(root, "source.md", body),
                    write(root, "readback.md", body),
                    root,
                )
                self.assertFalse(marker.exists())
            self.assertEqual(code, 1)
            for label in ("团队", "角色", "主技能", "版本", "阶段"):
                self.assertIn({"finding": "missing_field", "detail": label}, loaded["findings"])
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")
            self.assertEqual(loaded["independent_reload"], "NOT_TESTED")
            self.assertFalse(loaded["executed"])

    def test_a_missing_label_is_not_filled_by_a_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            text = TEXT.replace("阶段：未生效\n", "")
            code, loaded = parsed(write(root, "source.md", text), write(root, "readback.md", text), root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "missing_field", "detail": "阶段"}, loaded["findings"])
        self.assertEqual(loaded["core_rules"], "NOT_TESTED")

    def test_the_same_path_is_not_a_second_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cited = write(root, "source.md", TEXT)
            code, loaded = parsed(cited, cited, root)
        self.assertEqual(code, 1)
        self.assertEqual(loaded["findings"], [{"finding": "readback_is_source", "detail": "source.md"}])
        self.assertEqual(loaded["observed"], [])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_a_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = write(root, "source.md", TEXT)
            target = root / "real.md"
            target.write_bytes(TEXT.encode("utf-8"))
            os.symlink(target, root / "readback.md")
            digest = hashlib.sha256(TEXT.encode("utf-8")).hexdigest()
            code, loaded = parsed(source, f"readback.md {digest}", root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "readback_not_file", "detail": "readback.md"}, loaded["findings"])
        self.assertFalse(loaded["executed"])

    def test_a_symlink_root_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "real")
            os.mkdir(real)
            source = write(Path(real), "source.md", TEXT)
            readback = write(Path(real), "readback.md", TEXT)
            link = os.path.join(directory, "link")
            os.symlink(real, link)
            code, loaded = parsed(source, readback, real)
            self.assertEqual(code, 0)
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")
            code, loaded = parsed(source, readback, real + "/")
            self.assertEqual(code, 0)
            code, loaded = parsed(source, readback, real + "/.")
            self.assertEqual(code, 0)
            record = os.path.join(directory, "record.json")
            with open(record, "w", encoding="utf-8") as handle:
                json.dump({
                    "schema_version": "soul-readback/v1",
                    "source": source,
                    "readback": readback,
                }, handle)
            for value, expected in ((real + "/", 0), (link + "/", 5), (link + "/.", 5)):
                cli = subprocess.run(
                    [sys.executable, str(SCRIPT), "--record", record, "--root", value],
                    capture_output=True, timeout=20)
                self.assertEqual(cli.returncode, expected, value)
                report = json.loads(cli.stdout)
                self.assertEqual(report["s1_02"], "NOT_TESTED")
                if expected == 5:
                    self.assertEqual(report["reason"], "soul root is not a directory")
            for value in (link, link + "/", link + "/.", link + "/./"):
                code, loaded = parsed(source, readback, value)
                self.assertEqual(code, 5, value)
                self.assertEqual(loaded["result"], "INPUT_ERROR")
                self.assertEqual(loaded["reason"], "soul root is not a directory")
                self.assertEqual(loaded["s1_02"], "NOT_TESTED")
            parent = os.path.join(directory, "b")
            os.mkdir(parent)
            child = os.path.join(parent, "child")
            os.mkdir(child)
            lexical = os.path.join(directory, "a")
            os.mkdir(lexical)
            alias = os.path.join(lexical, "link")
            os.symlink(child, alias)
            other = "团队：另一组\n角色：执行\n主技能：pack@1\n版本：1\n阶段：未生效\n"
            parent_source = write(Path(parent), "source.md", TEXT)
            parent_readback = write(Path(parent), "readback.md", TEXT)
            write(Path(lexical), "source.md", other)
            write(Path(lexical), "readback.md", other)
            code, loaded = parsed(parent_source, parent_readback, alias + "/..")
            self.assertEqual(code, 0)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")
            code, loaded = parsed(parent_source, parent_readback, lexical)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "source_sha_mismatch", "detail": "source.md"}, loaded["findings"])

    def test_a_constant_return_stub_is_not_a_readback(self):
        cases = {
            "js": "/*\n" + TEXT + "*/\nfunction probe() { return 1; }\n",
            "go": "/*\n" + TEXT + "*/\npackage probe\nfunc probe() int { return 1 }\n",
        }
        for suffix, text in cases.items():
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                code, loaded = parsed(
                    write(root, f"source.{suffix}", text),
                    write(root, f"readback.{suffix}", text),
                    root,
                )
            self.assertEqual(code, 1, suffix)
            self.assertIn({"finding": "source_noop", "detail": f"source.{suffix}"}, loaded["findings"])
            self.assertIn({"finding": "readback_noop", "detail": f"readback.{suffix}"}, loaded["findings"])
            self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_a_statement_outside_an_inner_block_is_not_a_noop(self):
        text = "/*\n" + TEXT + "*/\nint main() { if (1) {} puts(\"real operation\"); return 0; }\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, loaded = parsed(write(root, "source.c", text), write(root, "readback.c", text), root)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["s1_02"], "NOT_TESTED")

    def test_repeated_labels_and_unterminated_comments_stay_bounded(self):
        labels = "团队" * 200000
        comments = ("/*\n" + TEXT + "*/\n") + ("/*x" * 80000)
        started = time.perf_counter()
        self.assertFalse(soul.field_present(labels, "团队"))
        self.assertTrue(soul.file_is_noop("source.js", comments.encode("utf-8")))
        self.assertLess(time.perf_counter() - started, 5)

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = root / "record.json"
            record.write_text(json.dumps({
                "schema_version": "soul-readback/v1",
                "source": write(root, "source.md", TEXT),
                "readback": write(root, "readback.md", TEXT),
            }), encoding="utf-8")
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(record), "--root", str(root)],
                capture_output=True, timeout=20)
            self.assertEqual(quiet.returncode, 0)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["s1_02"], "NOT_TESTED")
            self.assertEqual(report["core_rules"], "NOT_TESTED")
            self.assertFalse(report["executed"])
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(root / "absent.json"), "--root", str(root)],
                capture_output=True, timeout=20)
            self.assertEqual(missing.returncode, 5)
            self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
