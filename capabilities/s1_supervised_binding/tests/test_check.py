import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAP = HERE.parent
sys.path.insert(0, str(CAP))

import check  # noqa: E402

EXPECTED = CAP / "fixtures" / "expected-20261119.json"
EXCLUDED = CAP / "fixtures" / "excluded-20261108.json"
NOT_BEFORE = "2026-12-20T09:00:00+08:00"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    return sha(Path(path).read_bytes())


class BindingCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()
        self.ids = [e["id"] for e in json.loads(EXPECTED.read_text())["items"]]
        self.sources = {e["id"]: e["source"] for e in json.loads(EXPECTED.read_text())["items"]}
        self.binding = self.make_binding()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"path": rel, "sha256": sha(data)}

    def make_binding(self):
        items = []
        for n, item_id in enumerate(self.ids):
            art = self.put(f"artifacts/{item_id}.txt", f"snapshot {item_id}\n".encode())
            rec = self.put(f"supervision/{item_id}.log", f"step S1 checked {item_id}\n".encode())
            items.append({
                "id": item_id,
                "source": self.sources[item_id],
                "supervision": {
                    "supervisor": "synthetic-supervisor",
                    "observed_at": f"2026-12-20T10:{n:02d}:00+08:00",
                    "step_ids": ["S1", "S2"],
                    "record_path": rec["path"],
                    "record_sha256": rec["sha256"],
                },
                "artifact": art,
            })
        delivery = self.put("delivery/summary.md", ("\n".join(self.ids) + "\n").encode())
        out = self.put(
            "recount/output.json",
            json.dumps({"item_count": 7, "ids": self.ids}, ensure_ascii=False).encode() + b"\n",
        )
        return {
            "schema_version": check.SCHEMA,
            "producer": "synthetic-producer",
            "window": {"start": "2026-12-20T10:00:00+08:00", "end": "2026-12-20T12:00:00+08:00"},
            "items": items,
            "delivery": delivery,
            "recount": {
                "verifier": "synthetic-verifier",
                "command": "touch SHOULD_NOT_EXIST",
                "exit_code": 0,
                "item_count": 7,
                "observed_at": "2026-12-20T11:30:00+08:00",
                "output_path": out["path"],
                "output_sha256": out["sha256"],
            },
            "final_sha256": sha(check.canonical_items(items)),
        }

    def run_cli(self, binding=None, expected_sha=None, root=None):
        binding = self.binding if binding is None else binding
        path = Path(self.tmp.name) / "binding.json"
        path.write_text(json.dumps(binding))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--binding", str(path),
                "--root", str(root or self.root),
                "--expected", str(EXPECTED),
                "--expected-sha256", expected_sha or file_sha(EXPECTED),
                "--excluded", str(EXCLUDED),
                "--excluded-sha256", file_sha(EXCLUDED),
                "--not-before", NOT_BEFORE,
            ])
        return code, json.loads(buf.getvalue())

    def refinal(self, binding):
        binding["final_sha256"] = sha(check.canonical_items(binding["items"]))
        return binding


class TestComplete(BindingCase):
    def test_complete_binding_is_bound_but_never_a_pass(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["binding"], "BOUND")
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIsNone(out["evidence_stage"])
        self.assertFalse(out["identity_authenticated"])
        self.assertFalse(out["recorded_commands_executed"])
        self.assertEqual(sorted(out["items"]), sorted(self.ids))

    def test_shared_material_is_reported_not_judged(self):
        _, out = self.run_cli()
        self.assertEqual(out["shared_material"], [])
        ref = self.put("one.txt", ("\n".join(self.ids) + "\n").encode())
        for item in self.binding["items"]:
            item["artifact"] = ref
            item["supervision"].update(record_path=ref["path"], record_sha256=ref["sha256"])
        self.binding["delivery"] = ref
        code, out = self.run_cli(self.refinal(self.binding))
        self.assertEqual((code, out["binding"]), (0, "BOUND"), out)
        roles = [f"{i}:{role}" for i in self.ids for role in ("artifact", "supervision_record")]
        self.assertEqual(out["shared_material"], [{"sha256": ref["sha256"], "used_by": roles + ["delivery"]}])

    def test_recorded_command_is_not_executed(self):
        cwd = os.getcwd()
        os.chdir(self.root)
        try:
            self.run_cli()
        finally:
            os.chdir(cwd)
        self.assertFalse((self.root / "SHOULD_NOT_EXIST").exists())

    def test_fixture_lists_are_disjoint_seven_each(self):
        exp = {e["source"] for e in json.loads(EXPECTED.read_text())["items"]}
        exc = {e["source"] for e in json.loads(EXCLUDED.read_text())["items"]}
        self.assertEqual((len(exp), len(exc)), (7, 7))
        self.assertEqual(exp & exc, set())


class TestIncomplete(BindingCase):
    def assert_item_problem(self, binding, item_id, problem):
        code, out = self.run_cli(binding)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["binding"], "INCOMPLETE")
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIn(problem, out["items"][item_id])

    def assert_top_problem(self, binding, problem):
        code, out = self.run_cli(binding)
        self.assertEqual(code, 1, out)
        self.assertTrue(any(p.startswith(problem) for p in out["problems"]), out["problems"])

    def test_missing_item(self):
        b = copy.deepcopy(self.binding)
        b["items"] = b["items"][1:]
        self.refinal(b)
        self.assert_item_problem(b, "issue-6", "item_absent")

    def test_backfilled_supervision(self):
        b = copy.deepcopy(self.binding)
        b["items"][0]["supervision"]["observed_at"] = "2026-11-19T10:00:00+08:00"
        self.assert_item_problem(b, "issue-6", "supervision_backfilled")

    def test_window_before_approval(self):
        b = copy.deepcopy(self.binding)
        b["window"]["start"] = "2026-11-19T09:00:00+08:00"
        self.assert_top_problem(b, "window_before_approval")

    def test_supervision_without_offset(self):
        b = copy.deepcopy(self.binding)
        b["items"][2]["supervision"]["observed_at"] = "2026-12-20T10:02:00"
        self.assert_item_problem(b, "pr-84", "supervision_time_invalid")

    def test_supervisor_is_producer(self):
        b = copy.deepcopy(self.binding)
        b["items"][1]["supervision"]["supervisor"] = "synthetic-producer"
        self.assert_item_problem(b, "pr-83", "supervisor_is_producer")

    def test_no_supervision_steps(self):
        b = copy.deepcopy(self.binding)
        b["items"][3]["supervision"]["step_ids"] = []
        self.assert_item_problem(b, "pr-85", "supervision_steps_absent")

    def test_supervision_record_unrelated(self):
        b = copy.deepcopy(self.binding)
        ref = self.put("supervision/other.log", b"step S1 checked something else\n")
        b["items"][4]["supervision"]["record_path"] = ref["path"]
        b["items"][4]["supervision"]["record_sha256"] = ref["sha256"]
        self.refinal(b)
        self.assert_item_problem(b, "pr-86", "supervision_record_unrelated")

    def test_artifact_sha_mismatch(self):
        (self.root / "artifacts" / "pr-87.txt").write_bytes(b"changed after binding\n")
        self.assert_item_problem(self.binding, "pr-87", "artifact_sha_mismatch")

    def test_empty_artifact(self):
        b = copy.deepcopy(self.binding)
        b["items"][6]["artifact"] = self.put("artifacts/empty.txt", b"  \n")
        self.refinal(b)
        self.assert_item_problem(b, "pr-88", "artifact_empty")

    def test_artifact_symlink(self):
        target = self.root / "artifacts" / "issue-6.txt"
        link = self.root / "artifacts" / "link.txt"
        link.symlink_to(target)
        b = copy.deepcopy(self.binding)
        b["items"][0]["artifact"] = {"path": "artifacts/link.txt", "sha256": sha(target.read_bytes())}
        self.assert_item_problem(b, "issue-6", "artifact_symlink_or_not_dir")

    def test_artifact_path_traversal(self):
        b = copy.deepcopy(self.binding)
        b["items"][0]["artifact"]["path"] = "../outside.txt"
        self.assert_item_problem(b, "issue-6", "artifact_path_invalid")

    def test_source_from_excluded_sample(self):
        b = copy.deepcopy(self.binding)
        b["items"][0]["source"] = "https://github.com/TaiLaiCai/ai-trust-review/issues/1"
        self.refinal(b)
        self.assert_item_problem(b, "issue-6", "source_in_excluded_sample")

    def test_unexpected_item(self):
        b = copy.deepcopy(self.binding)
        extra = copy.deepcopy(b["items"][0])
        extra["id"] = "pr-4"
        b["items"].append(extra)
        self.refinal(b)
        self.assert_top_problem(b, "unexpected_item")

    def test_duplicate_item(self):
        b = copy.deepcopy(self.binding)
        b["items"].append(copy.deepcopy(b["items"][0]))
        self.refinal(b)
        self.assert_top_problem(b, "duplicate_item")

    def test_recount_verifier_is_supervisor(self):
        b = copy.deepcopy(self.binding)
        b["recount"]["verifier"] = "synthetic-supervisor"
        self.assert_top_problem(b, "recount_verifier_is_supervisor")

    def test_recount_verifier_is_producer(self):
        b = copy.deepcopy(self.binding)
        b["recount"]["verifier"] = "synthetic-producer"
        self.assert_top_problem(b, "recount_verifier_is_producer")

    def test_recount_count_and_exit(self):
        b = copy.deepcopy(self.binding)
        b["recount"]["item_count"] = 6
        b["recount"]["exit_code"] = True
        code, out = self.run_cli(b)
        self.assertEqual(code, 1)
        self.assertIn("recount_count_mismatch", out["problems"])
        self.assertIn("recount_exit_nonzero", out["problems"])

    def test_recount_output_absent(self):
        (self.root / "recount" / "output.json").unlink()
        self.assert_top_problem(self.binding, "recount_output_missing")

    def test_delivery_missing_item(self):
        b = copy.deepcopy(self.binding)
        b["delivery"] = self.put("delivery/summary.md", b"issue-6\npr-83\n")
        self.assert_top_problem(b, "delivery_missing_items")

    def test_delivery_substring_ids_do_not_count(self):
        b = copy.deepcopy(self.binding)
        fake = "\n".join(["issue-60", "pr-830", "pr-840", "pr-850", "pr-860", "pr-870", "pr-880"]) + "\n"
        b["delivery"] = self.put("delivery/summary.md", fake.encode())
        code, out = self.run_cli(b)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["binding"], "INCOMPLETE")
        self.assertTrue(any(p.startswith("delivery_missing_items:") for p in out["problems"]), out["problems"])

    def test_supervision_record_substring_id_unrelated(self):
        b = copy.deepcopy(self.binding)
        ref = self.put("supervision/other.log", b"step S1 checked pr-830 and issue-60\n")
        b["items"][4]["supervision"]["record_path"] = ref["path"]
        b["items"][4]["supervision"]["record_sha256"] = ref["sha256"]
        self.refinal(b)
        self.assert_item_problem(b, "pr-86", "supervision_record_unrelated")

    def test_recount_output_without_ids(self):
        b = copy.deepcopy(self.binding)
        b["recount"]["output_path"] = self.put("recount/output.json", b'{"items": 0}\n')["path"]
        b["recount"]["output_sha256"] = sha(b'{"items": 0}\n')
        code, out = self.run_cli(b)
        self.assertEqual(code, 1, out)
        self.assertTrue(any(p.startswith("recount_output_missing_items:") for p in out["problems"]), out["problems"])

    def test_artifact_string_is_absent_not_crash(self):
        b = copy.deepcopy(self.binding)
        b["items"][0]["artifact"] = "missing"
        self.refinal(b)
        code, out = self.run_cli(b)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIsNone(out["evidence_stage"])
        self.assertIn("artifact_absent", out["items"]["issue-6"])

    def test_supervision_string_does_not_crash_recount(self):
        b = copy.deepcopy(self.binding)
        b["items"][1]["supervision"] = "missing"
        self.refinal(b)
        code, out = self.run_cli(b)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIn("supervision_absent", out["items"]["pr-83"])

    def test_non_string_id_is_unexpected_not_crash(self):
        for value in (["issue-6"], {"x": 1}):
            with self.subTest(value=value):
                b = copy.deepcopy(self.binding)
                b["items"][0]["id"] = value
                self.refinal(b)
                self.assert_top_problem(b, "unexpected_item")
                self.assert_item_problem(b, "issue-6", "item_absent")

    def test_non_string_source_is_mismatch_not_crash(self):
        for value in (["x"], {"x": 1}):
            with self.subTest(value=value):
                b = copy.deepcopy(self.binding)
                b["items"][0]["source"] = value
                self.refinal(b)
                self.assert_item_problem(b, "issue-6", "source_mismatch")

    def test_nul_in_any_path_is_invalid_not_crash(self):
        for path in ("a\x00b", "a\x00b/c.txt"):
            with self.subTest(path=path):
                b = copy.deepcopy(self.binding)
                b["items"][0]["artifact"]["path"] = path
                b["items"][0]["supervision"]["record_path"] = path
                b["recount"]["output_path"] = path
                b["delivery"]["path"] = path
                self.assert_item_problem(b, "issue-6", "artifact_path_invalid")
                self.assert_item_problem(b, "issue-6", "supervision_record_path_invalid")
                self.assert_top_problem(b, "recount_output_path_invalid")
                self.assert_top_problem(b, "delivery_path_invalid")

    def test_surrounding_space_does_not_make_a_name_independent(self):
        b = copy.deepcopy(self.binding)
        b["items"][1]["supervision"]["supervisor"] = "synthetic-producer "
        self.assert_item_problem(b, "pr-83", "supervisor_is_producer")
        for name, problem in ((" synthetic-producer", "recount_verifier_is_producer"),
                              ("synthetic-supervisor ", "recount_verifier_is_supervisor")):
            with self.subTest(name=name):
                b = copy.deepcopy(self.binding)
                b["recount"]["verifier"] = name
                self.assert_top_problem(b, problem)

    def test_respelling_does_not_make_a_name_independent(self):
        spellings = ("Synthetic-Producer", "synthetic-\u200bproducer", "synthetic-\u00a0producer",
                     "\uff53ynthetic-producer", "synthetic-producer\ufe0f", "synthetic-\u3164producer")
        for name in spellings:
            with self.subTest(name=ascii(name)):
                b = copy.deepcopy(self.binding)
                b["items"][1]["supervision"]["supervisor"] = name
                self.assert_item_problem(b, "pr-83", "supervisor_is_producer")
                b = copy.deepcopy(self.binding)
                b["recount"]["verifier"] = name
                self.assert_top_problem(b, "recount_verifier_is_producer")
        b = copy.deepcopy(self.binding)
        b["recount"]["verifier"] = "SYNTHETIC-Supervisor"
        self.assert_top_problem(b, "recount_verifier_is_supervisor")

    def test_invisible_name_is_absent(self):
        for name in ("\u200b", " \ufe0f", "\u3164", 7):
            with self.subTest(name=ascii(name)):
                b = copy.deepcopy(self.binding)
                b["producer"] = b["recount"]["verifier"] = name
                b["items"][1]["supervision"]["supervisor"] = name
                self.assert_top_problem(b, "producer_absent")
                self.assert_top_problem(b, "recount_verifier_absent")
                self.assert_item_problem(b, "pr-83", "supervisor_absent")

    def test_recount_count_must_be_an_integer(self):
        b = copy.deepcopy(self.binding)
        b["recount"]["item_count"] = 7.0
        self.assert_top_problem(b, "recount_count_mismatch")

    def test_final_sha_mismatch(self):
        b = copy.deepcopy(self.binding)
        b["final_sha256"] = "0" * 64
        self.assert_top_problem(b, "final_sha_mismatch")


class TestContract(BindingCase):
    def test_untrusted_expected_list(self):
        code, out = self.run_cli(expected_sha="1" * 64)
        self.assertEqual(code, 2)
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIsNone(out["evidence_stage"])
        self.assertIs(out["identity_authenticated"], False)
        self.assertIs(out["recorded_commands_executed"], False)

    def test_unusable_json_is_a_contract_error_not_crash(self):
        good = json.dumps(self.binding)
        cases = {
            "lone surrogate": good.replace('"issue-6"', '"\\ud800"', 1),
            "oversized integer": good.replace('"item_count": 7', '"item_count": ' + "7" * 5000),
            "deep nesting": "[" * 200000 + "]" * 200000,
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assertNotEqual(text, good)
                path = Path(self.tmp.name) / "bad.json"
                path.write_text(text)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = check.main([
                        "--binding", str(path), "--root", str(self.root),
                        "--expected", str(EXPECTED), "--expected-sha256", file_sha(EXPECTED),
                        "--excluded", str(EXCLUDED), "--excluded-sha256", file_sha(EXCLUDED),
                        "--not-before", NOT_BEFORE,
                    ])
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(buf.getvalue())["s1_05"], "NOT_TESTED")

    def test_nesting_limit_is_fixed_not_interpreter_dependent(self):
        def nested(depth):
            return ("[" * depth + "]" * depth).encode()

        check.load_json(nested(check.MAX_DEPTH), "x")
        check.load_json(b'{"a":' * check.MAX_DEPTH + b"1" + b"}" * check.MAX_DEPTH, "x")
        self.binding["items"][0]["id"] = "NESTED"
        text = json.dumps(self.binding)
        # The id sits three containers deep: binding, items, item.
        for depth in (check.MAX_DEPTH - 2, 990, 9990, 74600, 74627, 74628):
            with self.subTest(depth=depth):
                path = Path(self.tmp.name) / "deep.json"
                path.write_text(text.replace('"NESTED"', nested(depth).decode()))
                proc = self.run_process(path)
                self.assertEqual(proc.returncode, 2, proc.stderr[-300:])
                self.assertEqual(json.loads(proc.stdout)["s1_05"], "NOT_TESTED")

    def test_output_does_not_depend_on_stdout_encoding(self):
        self.binding["items"][0]["id"] = "编号"
        path = Path(self.tmp.name) / "binding.json"
        path.write_text(json.dumps(self.binding))
        cases = {"unexpected id": (EXPECTED, 1), "missing list": (Path(self.tmp.name) / "清单.json", 2)}
        for name, (expected, code) in cases.items():
            with self.subTest(name=name):
                proc = self.run_process(path, expected, {"PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"})
                self.assertEqual(proc.returncode, code, proc.stderr[-300:])
                self.assertEqual(json.loads(proc.stdout)["s1_05"], "NOT_TESTED")

    def run_process(self, binding, expected=EXPECTED, env=None):
        return subprocess.run([
            sys.executable, "-B", str(CAP / "check.py"),
            "--binding", str(binding), "--root", str(self.root),
            "--expected", str(expected), "--expected-sha256", file_sha(EXPECTED),
            "--excluded", str(EXCLUDED), "--excluded-sha256", file_sha(EXCLUDED),
            "--not-before", NOT_BEFORE,
        ], capture_output=True, text=True, env={**os.environ, **(env or {})})

    def test_wrong_schema(self):
        b = copy.deepcopy(self.binding)
        b["schema_version"] = "s1-05-binding/v0"
        code, out = self.run_cli(b)
        self.assertEqual(code, 2)

    def test_duplicate_json_key(self):
        path = Path(self.tmp.name) / "dup.json"
        path.write_text('{"schema_version": "x", "schema_version": "y"}')
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--binding", str(path), "--root", str(self.root),
                "--expected", str(EXPECTED), "--expected-sha256", file_sha(EXPECTED),
                "--excluded", str(EXCLUDED), "--excluded-sha256", file_sha(EXCLUDED),
                "--not-before", NOT_BEFORE,
            ])
        self.assertEqual(code, 2)

    def test_not_before_requires_offset(self):
        path = Path(self.tmp.name) / "binding.json"
        path.write_text(json.dumps(self.binding))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--binding", str(path), "--root", str(self.root),
                "--expected", str(EXPECTED), "--expected-sha256", file_sha(EXPECTED),
                "--excluded", str(EXCLUDED), "--excluded-sha256", file_sha(EXCLUDED),
                "--not-before", "2026-12-20T09:00:00",
            ])
        self.assertEqual(code, 2)

    def test_symlink_root_written_with_slash_or_dot_is_contract_error(self):
        link = Path(self.tmp.name) / "link"
        link.symlink_to(self.root, target_is_directory=True)
        raw = str(link)
        for written in (raw, raw + "/", raw + "/.", raw + "/./"):
            code, out = self.run_cli(root=written)
            self.assertEqual(code, 2, written)
            self.assertIn("contract_error", out)
            self.assertEqual(out["s1_05"], "NOT_TESTED")
            self.assertIsNone(out["evidence_stage"])
        for written in (str(self.root) + "/", str(self.root) + "/."):
            code, out = self.run_cli(root=written)
            self.assertEqual((code, out["binding"], out["s1_05"]), (0, "BOUND", "NOT_TESTED"), written)

    def test_parent_segment_follows_the_link_target(self):
        lexical = Path(self.tmp.name) / "lexical"
        target = Path(self.tmp.name) / "target-parent"
        child = target / "child"
        lexical.mkdir()
        child.mkdir(parents=True)
        for name in ("artifacts", "supervision", "delivery", "recount"):
            shutil.copytree(self.root / name, target / name)
            shutil.copytree(self.root / name, lexical / name)
        (lexical / "delivery" / "summary.md").write_bytes(b"lexical only\n")
        link = lexical / "plink"
        link.symlink_to(child, target_is_directory=True)
        code, out = self.run_cli(root=str(target))
        self.assertEqual((code, out["binding"]), (0, "BOUND"))
        code, out = self.run_cli(root=str(lexical))
        self.assertEqual((code, out["binding"]), (1, "INCOMPLETE"))
        code, out = self.run_cli(root=str(link) + "/..")
        self.assertEqual((code, out["binding"], out["s1_05"]), (0, "BOUND", "NOT_TESTED"))

    def test_fifo_binding_is_contract_error(self):
        fifo = Path(self.tmp.name) / "binding.fifo"
        os.mkfifo(fifo)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--binding", str(fifo), "--root", str(self.root),
                "--expected", str(EXPECTED), "--expected-sha256", file_sha(EXPECTED),
                "--excluded", str(EXCLUDED), "--excluded-sha256", file_sha(EXCLUDED),
                "--not-before", NOT_BEFORE,
            ])
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(out["s1_05"], "NOT_TESTED")
        self.assertIsNone(out["evidence_stage"])


if __name__ == "__main__":
    unittest.main()
