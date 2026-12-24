import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
spec = importlib.util.spec_from_file_location("registry", ROOT / "registry.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)

REG = "capabilities/loop_closure/tests/test_registry.py::test_index_clear_keeps_red_green_not_tested"
OLD = "a" * 64
NEW = "b" * 64
TS = "2026-11-02T09:00+08:00"
TS2 = "2026-11-02T10:00+08:00"
COLUMNS = list(r.REQUIRED_COLUMNS)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


def entry(test=REG, fix="hard", closed=True, old=OLD, new=NEW, ts=TS, eid="C-1"):
    return {
        "id": eid, "closed": closed, "fix_kind": fix, "test_registration": test,
        "old_impl_sha256": old, "new_impl_sha256": new, "registered_by": "apo",
        "closed_at": ts,
    }


def index(entries):
    return encode({"schema_version": "correction-index/v1", "entries": entries})


def line(cells):
    return "| " + " | ".join(cells) + " |"


def table(headers, rows):
    sep = line("---" for _ in headers)
    return "\n".join([line(headers), sep, *[line(row) for row in rows]]) + "\n"


def impl_ref(relative):
    digest = hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
    return f"{relative} {digest}"


OLD_FILE = "capabilities/loop_closure/registry.py"
NEW_FILE = "capabilities/loop_closure/ticket.py"


def valid_row(test=REG, ts=TS, eid="C-1", old=None, new=None):
    return [eid, "true", "hard", test, OLD if old is None else old, NEW if new is None else new, "apo", ts]


def parsed(result):
    return json.loads(result[1])


def findings(result):
    return [item["finding"] for item in parsed(result).get("findings", [])]


class IndexTests(unittest.TestCase):
    def test_caller_bytes_are_not_the_registration_file(self):
        forged = {REG: b"def test_index_clear_keeps_red_green_not_tested(self):\n    pass\n"}
        reason = "caller source bytes are not the registration file"
        for root in (forged, b"def test_ok(self):\n    assert result == 1\n"):
            code, raw = r.assess_index(index([entry()]), root)
            loaded = parsed((code, raw))
            self.assertEqual(code, 5)
            self.assertEqual(loaded["result"], "INPUT_ERROR")
            self.assertEqual(loaded["reason"], reason)
            self.assertEqual(loaded["old_impl_red_green"], "NOT_TESTED")
            code, raw = r.assess_registry_table(table(COLUMNS, [valid_row()]), root)
            loaded = parsed((code, raw))
            self.assertEqual(code, 5)
            self.assertEqual(loaded["result"], "INPUT_ERROR")
            self.assertEqual(loaded["reason"], reason)

    def test_forged_def_in_comment_or_string_is_missing(self):
        names = "fake.py::test_index_clear_keeps_red_green_not_tested"
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fake.py").write_text(
                "# def test_index_clear_keeps_red_green_not_tested(self):\npass\n",
                encoding="utf-8",
            )
            code, raw = r.assess_index(index([entry(test=names)]), directory)
        self.assertEqual(code, 1)
        self.assertIn("missing_test_name", findings((code, raw)))

    def test_forged_def_inside_string_literal_is_missing(self):
        names = "fake.py::test_index_clear_keeps_red_green_not_tested"
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fake.py").write_text(
                'DOC = """\ndef test_index_clear_keeps_red_green_not_tested(self):\n"""\n',
                encoding="utf-8",
            )
            code, raw = r.assess_index(index([entry(test=names)]), directory)
        self.assertEqual(code, 1)
        self.assertIn("missing_test_name", findings((code, raw)))

    def test_unparseable_registration_is_missing_not_crash(self):
        names = "fake.py::test_index_clear_keeps_red_green_not_tested"
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fake.py").write_bytes(b"def (:")
            code, raw = r.assess_index(index([entry(test=names)]), directory)
        self.assertEqual(code, 1)
        self.assertIn("missing_test_name", findings((code, raw)))

    def test_index_clear_keeps_red_green_not_tested(self):
        code, raw = r.assess_index(index([entry(old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))]), REPO)
        body = json.loads(raw)
        self.assertEqual(code, 0)
        self.assertEqual(body["result"], "NO_REGRESSION")
        self.assertNotIn("CLOSED", body["result"])
        self.assertEqual(body["old_impl_red_green"], "NOT_TESTED")
        self.assertEqual(body["entries"], [{"id": "C-1", "closed": True, "fix_kind": "hard"}])
        self.assertEqual([item["role"] for item in body["implementations"]], ["old_impl_sha256", "new_impl_sha256"])
        self.assertIn("NOT_TESTED", body["scope"])

    def test_a_blank_impl_file_is_not_the_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blank = root / "old.py"
            blank.write_text(" \n", encoding="utf-8")
            old = f"old.py {hashlib.sha256(blank.read_bytes()).hexdigest()}"
            new_path = root / "new.py"
            new_path.write_text("def changed():\n    return 1\n", encoding="utf-8")
            new = f"new.py {hashlib.sha256(new_path.read_bytes()).hexdigest()}"
            reg = root / "t.py"
            reg.write_text("def test_ok(self):\n    assert result == 1\n", encoding="utf-8")
            code, raw = r.assess_index(index([entry(
                test="t.py::test_ok", old=old, new=new,
            )]), root)
        loaded = json.loads(raw)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "impl_blank", "detail": "C-1 old_impl_sha256"}, loaded["findings"])
        self.assertEqual(loaded["old_impl_red_green"], "NOT_TESTED")

    def test_a_pass_only_registration_is_not_a_test(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_path = root / "old.py"
            new_path = root / "new.py"
            old_path.write_text("def changed():\n    return 1\n", encoding="utf-8")
            new_path.write_text("def changed():\n    return 2\n", encoding="utf-8")
            reg = root / "t.py"
            for body in (
                "    pass\n", "    return\n", "    return None\n", "    assert True\n",
                "    assert 1 == 1\n", "    assert 1 + 1 == 2\n", "    assert -1 < 0\n",
                "    assert [1] == [1]\n",
            ):
                reg.write_text("def test_ok(self):\n" + body, encoding="utf-8")
                code, raw = r.assess_index(index([entry(
                    test="t.py::test_ok",
                    old=f"old.py {hashlib.sha256(old_path.read_bytes()).hexdigest()}",
                    new=f"new.py {hashlib.sha256(new_path.read_bytes()).hexdigest()}",
                )]), root)
                loaded = json.loads(raw)
                self.assertEqual(code, 1, body)
                self.assertIn({"finding": "registration_empty", "detail": "t.py::test_ok"}, loaded["findings"])
        self.assertEqual(loaded["old_impl_red_green"], "NOT_TESTED")

    def test_a_nested_function_is_not_the_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_path = root / "old.py"
            new_path = root / "new.py"
            old_path.write_text("def changed():\n    return 1\n", encoding="utf-8")
            new_path.write_text("def changed():\n    return 2\n", encoding="utf-8")
            reg = root / "t.py"
            reg.write_text(
                "def hide():\n    def test_ok(self):\n        return 1\n",
                encoding="utf-8",
            )
            code, raw = r.assess_index(index([entry(
                test="t.py::test_ok",
                old=f"old.py {hashlib.sha256(old_path.read_bytes()).hexdigest()}",
                new=f"new.py {hashlib.sha256(new_path.read_bytes()).hexdigest()}",
            )]), root)
        loaded = json.loads(raw)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "missing_test_name", "detail": "t.py::test_ok"}, loaded["findings"])
        self.assertEqual(loaded["old_impl_red_green"], "NOT_TESTED")

    def test_a_status_impl_file_is_not_the_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_path = root / "old.py"
            new_path = root / "new.py"
            old_path.write_text("def changed():\n    return 1\n", encoding="utf-8")
            new_path.write_text("PASS\n", encoding="utf-8")
            reg = root / "t.py"
            reg.write_text("def test_ok(self):\n    return 1\n", encoding="utf-8")
            code, raw = r.assess_index(index([entry(
                test="t.py::test_ok",
                old=f"old.py {hashlib.sha256(old_path.read_bytes()).hexdigest()}",
                new=f"new.py {hashlib.sha256(new_path.read_bytes()).hexdigest()}",
            )]), root)
        loaded = json.loads(raw)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "impl_status", "detail": "C-1 new_impl_sha256"}, loaded["findings"])
        self.assertEqual(loaded["old_impl_red_green"], "NOT_TESTED")

    def test_a_bare_impl_digest_is_not_the_file(self):
        code, raw = r.assess_index(index([entry()]), REPO)
        self.assertEqual(code, 1)
        self.assertEqual(findings((code, raw)).count("impl_bytes_not_observed"), 2)
        self.assertEqual(parsed((code, raw))["old_impl_red_green"], "NOT_TESTED")
        self.assertNotEqual(parsed((code, raw))["result"], "NO_REGRESSION")

    def test_impl_file_must_match_the_recorded_digest(self):
        wrong = f"{OLD_FILE} {'c' * 64}"
        missing = f"capabilities/loop_closure/missing-impl.py {'d' * 64}"
        code, raw = r.assess_index(index([entry(old=wrong, new=impl_ref(NEW_FILE))]), REPO)
        self.assertIn("impl_sha_mismatch", findings((code, raw)))
        code, raw = r.assess_index(index([entry(old=missing, new=impl_ref(NEW_FILE))]), REPO)
        self.assertIn("impl_file_absent", findings((code, raw)))
        self.assertEqual(parsed((code, raw))["old_impl_red_green"], "NOT_TESTED")

    def test_symlink_root_and_leaf_are_not_the_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            (real / "t.py").write_text("def test_ok(self):\n    assert result == 1\n", encoding="utf-8")
            link = root / "link"
            os.symlink(real, link)
            code, raw = r.assess_index(index([entry(test="t.py::test_ok")]), link)
            self.assertEqual(code, 5)
            self.assertEqual(parsed((code, raw))["result"], "INPUT_ERROR")
            for suffix in ("/", "/.", "/./"):
                code, raw = r.assess_index(index([entry(test="t.py::test_ok")]), str(link) + suffix)
                self.assertEqual(code, 5, suffix)
                self.assertEqual(parsed((code, raw))["result"], "INPUT_ERROR")
                code, raw = r.assess_registry_table(
                    table(COLUMNS, [valid_row(test="t.py::test_ok")]),
                    str(link) + suffix,
                )
                self.assertEqual(code, 5, suffix)
                self.assertEqual(parsed((code, raw))["result"], "INPUT_ERROR")
            parent = root / "parent"
            parent.mkdir()
            child = parent / "child"
            child.mkdir()
            alias = real / "alias"
            os.symlink(child, alias)
            (parent / "only_parent.py").write_text(
                "def test_ok(self):\n    assert result == 1\n", encoding="utf-8")
            code, raw = r.assess_index(
                index([entry(test="only_parent.py::test_ok")]), str(alias) + "/..")
            self.assertNotEqual(code, 5)
            self.assertNotIn("missing_test_name", findings((code, raw)))
            target = root / "target.py"
            target.write_text("def test_ok(self):\n    assert result == 1\n", encoding="utf-8")
            os.symlink(target, root / "t.py")
            code, raw = r.assess_index(index([entry(
                test="t.py::test_ok", old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE),
            )]), root)
            self.assertEqual(code, 1)
            self.assertIn("missing_test_name", findings((code, raw)))

    def test_soft_fix_is_not_rewritten_to_hard(self):
        code, raw = r.assess_index(
            index([entry(fix="soft", closed=True, old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))]),
            REPO,
        )
        body = json.loads(raw)
        self.assertEqual(code, 1)
        self.assertEqual(body["entries"][0]["fix_kind"], "soft")
        self.assertTrue(body["entries"][0]["closed"])
        self.assertIn({"finding": "soft_marked_closed", "detail": "C-1"}, body["findings"])
        self.assertEqual(body["old_impl_red_green"], "NOT_TESTED")
        open_soft = entry(fix="soft", closed=False, old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))
        code, raw = r.assess_index(index([open_soft]), REPO)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(raw)["entries"][0]["fix_kind"], "soft")
        row = valid_row(old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))
        row[2] = "soft"
        code, raw = r.assess_registry_table(table(COLUMNS, [row]), REPO)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "soft_marked_closed", "detail": "row 1"}, json.loads(raw)["findings"])
        row[1] = "false"
        code, raw = r.assess_registry_table(table(COLUMNS, [row]), REPO)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(raw)["findings"], [])

    def test_empty_and_unknown_test_names(self):
        rows = [
            entry(test="", eid="C-1", ts=TS),
            entry(test="pkg/tests/test_missing.py::test_not_in_source", eid="C-2", ts=TS2),
            entry(test="pkg/tests/test_missing.py::\u200b", eid="C-3", ts="2026-11-02T11:00+08:00"),
        ]
        code, raw = r.assess_index(index(rows), REPO)
        self.assertEqual(code, 1)
        got = findings((code, raw))
        self.assertEqual(got.count("empty_test_name"), 2)
        self.assertIn("missing_test_name", got)
        self.assertEqual(parsed((code, raw))["old_impl_red_green"], "NOT_TESTED")

    def test_equal_impl_shas_are_a_finding(self):
        code, raw = r.assess_index(index([entry(new=OLD)]), REPO)
        self.assertEqual(code, 1)
        self.assertIn("impl_sha_not_distinct", findings((code, raw)))

    def test_index_input_errors_stay_5_and_do_not_claim_red_green(self):
        cases = [
            index([entry(ts="2026-11-02T09:00:00Z")]),
            index([entry(ts=TS2), entry(eid="C-2", ts=TS)]),
            index([entry(), entry(eid="C-1", ts=TS2)]),
            encode({"schema_version": "correction-index/v1", "entries": [entry()], "status": "closed"}),
            b"",
        ]
        for raw in cases:
            code, out = r.assess_index(raw, REPO)
            self.assertEqual(code, 5, raw[:80])
            self.assertEqual(parsed((code, out))["result"], "INPUT_ERROR")
            self.assertEqual(parsed((code, out))["old_impl_red_green"], "NOT_TESTED")
            self.assertNotEqual(code, 1)

    def test_repeated_paths_are_read_once_and_limits_exit_5(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "old.py").write_text("def changed():\n    return 1\n", encoding="utf-8")
            (root / "new.py").write_text("def changed():\n    return 2\n", encoding="utf-8")
            (root / "t.py").write_text("def test_ok(self):\n    assert result == 1\n", encoding="utf-8")
            old = f"old.py {hashlib.sha256((root / 'old.py').read_bytes()).hexdigest()}"
            new = f"new.py {hashlib.sha256((root / 'new.py').read_bytes()).hexdigest()}"
            rows = [
                entry(
                    test="t.py::test_ok", old=old, new=new, eid=f"C-{index + 1}",
                    ts=f"2026-11-02T{9 + index // 60:02d}:{index % 60:02d}+08:00",
                )
                for index in range(80)
            ]
            code, raw = r.assess_index(index(rows), root)
            self.assertEqual(code, 0)
            self.assertEqual(parsed((code, raw))["old_impl_red_green"], "NOT_TESTED")
            too_many = [
                entry(
                    test="t.py::test_ok", old=old, new=new, eid=f"C-{index + 1}",
                    ts=f"2026-11-03T{index // 60:02d}:{index % 60:02d}+08:00",
                )
                for index in range(r.MAX_ENTRIES + 1)
            ]
            code, raw = r.assess_index(index(too_many), root)
            self.assertEqual(code, 5)
            self.assertEqual(parsed((code, raw))["reason"], "too many correction entries")
            previous = r.MAX_SCAN_BYTES
            r.MAX_SCAN_BYTES = 16
            try:
                code, raw = r.assess_index(index([entry(test="t.py::test_ok", old=old, new=new)]), root)
            finally:
                r.MAX_SCAN_BYTES = previous
            self.assertEqual(code, 5)
            self.assertEqual(parsed((code, raw))["reason"], "registry scan exceeds byte limit")
        huge = table(COLUMNS, [valid_row()]) + ("x" * (r.MAX_TABLE_BYTES))
        code, raw = r.assess_registry_table(huge, REPO)
        self.assertEqual(code, 5)
        self.assertEqual(parsed((code, raw))["reason"], "registry table exceeds byte limit")


class TableTests(unittest.TestCase):
    def test_exact_columns_pass(self):
        code, raw = r.assess_registry_table(
            table(COLUMNS, [valid_row(old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))]),
            REPO,
        )
        body = json.loads(raw)
        self.assertEqual(code, 0)
        self.assertEqual(body["result"], "NO_REGRESSION")
        self.assertNotIn("CLOSED", body["result"])
        self.assertEqual(body["columns"], COLUMNS)

    def test_hidden_table_column(self):
        headers = list(COLUMNS)
        headers[3] = "<!-- test_registration -->"
        code, raw = r.assess_registry_table(table(headers, [valid_row()]), REPO)
        self.assertEqual(code, 1)
        got = findings((code, raw))
        self.assertIn("hidden_table_column", got)
        self.assertIn("registry_columns_mismatch", got)

        hidden = list(valid_row())
        hidden[3] = f'<span style="display:none">{REG}</span>'
        code, raw = r.assess_registry_table(table(COLUMNS, [hidden]), REPO)
        self.assertEqual(code, 1)
        self.assertIn("hidden_table_column", findings((code, raw)))
        self.assertEqual(parsed((code, raw))["result"], "REGRESSION")

        boolean = list(COLUMNS)
        boolean[3] = "<span hidden>test_registration</span>"
        code, raw = r.assess_registry_table(table(boolean, [valid_row()]), REPO)
        self.assertEqual(code, 1)
        self.assertIn("hidden_table_column", findings((code, raw)))
        self.assertNotEqual(parsed((code, raw))["result"], "NO_REGRESSION")

        for form in (
            "<hidden>test_registration</hidden>",
            '<span style="display&#58;none">test_registration</span>',
            '<span aria-hidden="true">test_registration</span>',
            '<span style="font-size:0">test_registration</span>',
            '<span style="opacity:0">test_registration</span>',
        ):
            headers = list(COLUMNS)
            headers[3] = form
            code, raw = r.assess_registry_table(table(headers, [valid_row()]), REPO)
            self.assertEqual(code, 1, form)
            self.assertIn("hidden_table_column", findings((code, raw)), form)
            self.assertNotEqual(parsed((code, raw))["result"], "NO_REGRESSION", form)

    def test_missing_reordered_and_empty_test_names(self):
        short = [name for name in COLUMNS if name != "test_registration"]
        short_row = [cell for cell, name in zip(valid_row(), COLUMNS) if name != "test_registration"]
        code, raw = r.assess_registry_table(table(short, [short_row]), REPO)
        self.assertEqual(code, 1)
        self.assertIn("registry_columns_mismatch", findings((code, raw)))

        swapped_h = list(COLUMNS)
        swapped_h[0], swapped_h[1] = swapped_h[1], swapped_h[0]
        swapped_r = valid_row()
        swapped_r[0], swapped_r[1] = swapped_r[1], swapped_r[0]
        code, raw = r.assess_registry_table(table(swapped_h, [swapped_r]), REPO)
        self.assertEqual(code, 1)
        self.assertIn("registry_columns_mismatch", findings((code, raw)))

        blank = valid_row(test="   ")
        unknown = valid_row(test="pkg/tests/test_missing.py::test_not_in_source", ts=TS2, eid="C-2")
        code, raw = r.assess_registry_table(table(COLUMNS, [blank, unknown]), REPO)
        self.assertEqual(code, 1)
        got = findings((code, raw))
        self.assertIn("empty_test_name", got)
        self.assertIn("missing_test_name", got)
        self.assertEqual(got, sorted(got))

    def test_fullwidth_header_still_matches_column(self):
        headers = list(COLUMNS)
        headers[3] = "\uff54est_registration"
        code, raw = r.assess_registry_table(
            table(headers, [valid_row(old=impl_ref(OLD_FILE), new=impl_ref(NEW_FILE))]),
            REPO,
        )
        self.assertEqual((code, parsed((code, raw))["result"]), (0, "NO_REGRESSION"))
        self.assertEqual(parsed((code, raw))["implementations"][0]["role"], "old_impl_sha256")

    def test_bad_table_is_input_error_not_regression(self):
        self.assertEqual(r.assess_registry_table("", REPO)[0], 5)
        self.assertEqual(r.assess_registry_table(table(COLUMNS, [valid_row(ts="2026-11-02T09:00Z")]), REPO)[0], 5)
        code, raw = r.assess_registry_table("not a table", REPO)
        self.assertEqual(code, 5)
        self.assertEqual(parsed((code, raw))["result"], "INPUT_ERROR")


if __name__ == "__main__":
    unittest.main()
