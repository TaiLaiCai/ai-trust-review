import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
EVIDENCE = "docs/reviews/2026-11-02-worker-stage2-pilot.md"
FILE_SHA = "39f5e141d9651653cbf418682f678fae08406760f68f722fcc1bdd2960a857cf"
spec = importlib.util.spec_from_file_location("map_coverage", ROOT / "map_coverage.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ALIASES = {"生产方": ["producer", "Producer"], "验收方": ["reviewer"]}


def commit_in_checkout():
    proc = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--verify", "HEAD"],
        check=True, capture_output=True, text=True,
    )
    return proc.stdout.strip()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


def step(sid="s1", source=EVIDENCE + " " + FILE_SHA):
    return {"id": sid, "command": ["python3", "-m", "unittest"],
            "expected": "exit 0", "measured_source": source}


def document(steps=None, author="生产方", verifier="验收方"):
    return {"schema_version": "loop-map/v1", "author": author, "verifier": verifier,
            "steps": [step()] if steps is None else list(steps)}


def receipt_for(map_bytes, ids=("s1",)):
    return {"schema_version": "loop-map-receipt/v1",
            "map_sha256": hashlib.sha256(map_bytes).hexdigest(),
            "steps": [{"id": sid} for sid in ids]}


def run(doc=None, ids=None, expected=None, aliases=ALIASES, receipt=None, root=REPO):
    raw = encode(document() if doc is None else doc)
    rec = encode(receipt_for(raw, ids if ids is not None else tuple(
        step["id"] for step in (document() if doc is None else doc)["steps"]
    )) if receipt is None else receipt)
    pin = hashlib.sha256(raw).hexdigest() if expected is None else expected
    return m.assess_map(raw, rec, pin, aliases, root=root)


def body(result):
    return json.loads(result[1])


def names(result):
    return [item["finding"] for item in body(result).get("findings", [])]


class MapCoverageTests(unittest.TestCase):
    def test_matching_map_is_no_regression_and_not_closed(self):
        code, raw = run()
        parsed = json.loads(raw)
        self.assertEqual(code, 0)
        self.assertEqual(parsed["result"], "NO_REGRESSION")
        self.assertNotIn("CLOSED", parsed["result"])
        self.assertIn("not loop closure", parsed["scope"])
        self.assertEqual(parsed["findings"], [])
        self.assertEqual(parsed["measured"], [{"id": "s1", "sha256": FILE_SHA}])

    def test_a_named_script_must_be_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            measured = root / "log.txt"
            measured.write_text("measured log line\n", encoding="utf-8")
            digest = hashlib.sha256(measured.read_bytes()).hexdigest()
            missing = document([step("s1", "log.txt " + digest)])
            missing["steps"][0]["command"] = "python3 tools/missing.py"
            code, raw = run(missing, root=root)
            self.assertEqual(code, 1)
            self.assertIn("command_script_absent", names((code, raw)))
            self.assertIn("not loop closure", body((code, raw))["scope"])
            script = root / "tools" / "missing.py"
            script.parent.mkdir()
            script.write_text("def main():\n    pass\n", encoding="utf-8")
            code, raw = run(missing, root=root)
            self.assertEqual(code, 1)
            self.assertIn("command_script_noop", names((code, raw)))
            script.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")
            code, raw = run(missing, root=root)
            self.assertEqual(code, 0, raw)
            self.assertEqual(body((code, raw))["findings"], [])
            self.assertEqual(body((code, raw))["result"], "NO_REGRESSION")
            self.assertNotIn("CLOSED", body((code, raw))["result"])

    def test_a_list_shell_command_keeps_the_script_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            measured = root / "log.txt"
            measured.write_text("measured log line\n", encoding="utf-8")
            digest = hashlib.sha256(measured.read_bytes()).hexdigest()
            listed = document([step("s1", "log.txt " + digest)])
            listed["steps"][0]["command"] = ["bash", "-c", "python3 tools/missing.py"]
            code, raw = run(listed, root=root)
            self.assertEqual(code, 1)
            self.assertIn("command_script_absent", names((code, raw)))
            quoted = document([step("s1", "log.txt " + digest)])
            quoted["steps"][0]["command"] = "bash -c 'python3 tools/missing.py'"
            code, raw = run(quoted, root=root)
            self.assertEqual(code, 1)
            self.assertIn("command_script_absent", names((code, raw)))
            script = root / "tools" / "missing.py"
            script.parent.mkdir()
            script.write_text("def main():\n    value = len(\"pack\")\n    return value\n", encoding="utf-8")
            code, raw = run(listed, root=root)
            self.assertEqual(code, 0, raw)
            self.assertEqual(body((code, raw))["findings"], [])

    def test_repeated_steps_do_not_reread_the_same_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            measured = root / "big-log.txt"
            measured.write_text("measured log line\n" + ("pad line\n" * 40000), encoding="utf-8")
            digest = hashlib.sha256(measured.read_bytes()).hexdigest()
            steps = [
                {"id": f"s{index}", "command": ["python3", "-m", "unittest"],
                 "expected": "exit 0", "measured_source": "big-log.txt " + digest}
                for index in range(32)
            ]
            started = __import__("time").perf_counter()
            code, raw = run(document(steps), root=root)
            elapsed = __import__("time").perf_counter() - started
        self.assertEqual(code, 1)
        self.assertIn("same_measured", names((code, raw)))
        self.assertLess(elapsed, 2.0)

    def test_too_many_steps_are_an_input_error(self):
        steps = [step(f"s{index}") for index in range(65)]
        code, raw = run(document(steps))
        self.assertEqual(code, 5)
        self.assertEqual(body((code, raw))["result"], "INPUT_ERROR")
        self.assertIn("too many steps", body((code, raw))["reason"])

    def test_a_noop_source_is_not_a_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "const.py"
            script.write_text("def main():\n    return 1\n", encoding="utf-8")
            digest = hashlib.sha256(script.read_bytes()).hexdigest()
            code, raw = run(document([step("s1", "const.py " + digest)]), root=root)
        self.assertEqual(code, 1)
        self.assertIn("measured_source_noop", names((code, raw)))
        self.assertEqual(body((code, raw))["measured"], [])
        self.assertIn("not loop closure", body((code, raw))["scope"])
        self.assertNotIn("CLOSED", body((code, raw))["result"])

    def test_empty_steps_rejected(self):
        code, raw = run(document([]), ids=())
        self.assertEqual(code, 1)
        self.assertIn("empty_steps", names((code, raw)))
        self.assertEqual(body((code, raw))["result"], "REGRESSION")

    def test_missing_and_extra_coverage(self):
        doc = document([step("s1"), step("s2")])
        code, raw = run(doc, ids=("s1", "s3"))
        self.assertEqual(code, 1)
        self.assertEqual(names((code, raw)), ["coverage_extra", "coverage_missing", "same_measured"])
        details = {item["finding"]: item["detail"] for item in body((code, raw))["findings"]}
        self.assertEqual(details["coverage_missing"], "s2")
        self.assertEqual(details["coverage_extra"], "s3")

    def test_stale_map_sha(self):
        raw_doc = encode(document())
        pin = hashlib.sha256(raw_doc).hexdigest()
        other = "b" * 64
        receipt = receipt_for(raw_doc)
        receipt["map_sha256"] = other
        code, raw = m.assess_map(raw_doc, encode(receipt), pin, ALIASES, root=REPO)
        self.assertEqual(code, 1)
        self.assertIn("stale_map_sha", names((code, raw)))
        code, raw = m.assess_map(raw_doc, encode(receipt_for(raw_doc)), other, ALIASES, root=REPO)
        self.assertEqual(code, 1)
        self.assertIn("stale_map_sha", names((code, raw)))

    def test_author_alias_and_unicode_self_check(self):
        cases = [
            ("生产方", "生产方", None),
            ("producer", "Producer", None),
            ("producer", "pro\u200bducer", None),
            ("producer", "\uff50roducer", None),
            ("生产方", "producer", ALIASES),
            ("生产方", "Producer", ALIASES),
            ("producer", "生产方\u200b", ALIASES),
        ]
        for author, verifier, aliases in cases:
            code, raw = run(document([step()], author=author, verifier=verifier), aliases=aliases)
            self.assertEqual(code, 1, (author, verifier))
            self.assertIn("author_alias_self_check", names((code, raw)))

    def test_verifier_only_format_chars_is_missing(self):
        for verifier in ("", " \t", "\u200b", "\ufeff"):
            code, raw = run(document([step()], verifier=verifier), aliases=None)
            self.assertEqual(code, 1, repr(verifier))
            self.assertIn("verifier_not_independent", names((code, raw)))

    def test_distinct_names_pass(self):
        code, _ = run(document([step()], author="生产方", verifier="验收方\u200b"), aliases=None)
        self.assertEqual(code, 0)
        code, _ = run(document([step()], author="生产方", verifier="reviewer"))
        self.assertEqual(code, 0)

    def test_an_encoded_spelling_is_the_same_person(self):
        import base64
        import urllib.parse
        spellings = (
            base64.b64encode("生产方".encode()).decode("ascii"),
            "生产方".encode().hex(),
            urllib.parse.quote("生产方"),
            "&#29983;&#20135;&#26041;",
        )
        for verifier in spellings:
            code, raw = run(document([step()], author="生产方", verifier=verifier), aliases=None)
            self.assertEqual(code, 1, verifier)
            self.assertIn("author_alias_self_check", names((code, raw)))
            self.assertNotIn(verifier, raw.decode())
        other = base64.b64encode("验收方".encode()).decode("ascii")
        code, raw = run(document([step()], author="生产方", verifier=other), aliases=None)
        self.assertEqual(code, 0)
        self.assertNotIn(other, raw.decode())

    def test_author_whitespace_collapses_without_input_error(self):
        code, raw = run(document([step()], author="ad\u3000min", verifier="ad min"), aliases=None)
        self.assertEqual(code, 1)
        self.assertIn("author_alias_self_check", names((code, raw)))
        code, raw = run(document([step()], author="ad\u3000min", verifier="admin"), aliases=None)
        self.assertEqual(code, 0)
        self.assertEqual(body((code, raw))["result"], "NO_REGRESSION")

    def test_null_verifier_is_input_error(self):
        doc = document()
        doc["verifier"] = None
        self.assertEqual(run(doc)[0], 5)
        del doc["verifier"]
        self.assertEqual(run(doc)[0], 5)

    def test_malformed_inputs_are_input_errors(self):
        self.assertEqual(m.assess_map(b"", b"{}", "a" * 64, None)[0], 5)
        self.assertEqual(run(expected="zz")[0], 5)
        self.assertEqual(run(aliases=[])[0], 5)
        self.assertEqual(run(aliases={"生产方": ["验收方"], "验收方": ["生产方"]})[0], 5)
        doc = document()
        doc["steps"] = [step("s1"), step("s1")]
        self.assertEqual(run(doc)[0], 5)
        doc = document([step()])
        doc["status"] = "closed"
        self.assertEqual(run(doc)[0], 5)

    def test_a_blank_measured_source_is_not_a_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blank = root / "blank.txt"
            blank.write_text(" \n", encoding="utf-8")
            digest = hashlib.sha256(blank.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"blank.txt {digest}")]), root=root)
        self.assertEqual(code, 1)
        self.assertIn("measured_source_blank", names((code, raw)))
        self.assertEqual(body((code, raw))["measured"], [])
        self.assertEqual(body((code, raw))["result"], "REGRESSION")

    def test_a_status_word_is_not_a_measurement(self):
        import base64
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            status = root / "status.txt"
            status.write_text("exit 0\n", encoding="utf-8")
            digest = hashlib.sha256(status.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"status.txt {digest}")]), root=root)
            self.assertEqual(code, 1)
            self.assertIn("measured_source_status", names((code, raw)))
            self.assertEqual(body((code, raw))["measured"], [])
            blob = base64.b64encode(b"reproduced").decode("ascii")
            encoded = root / "encoded.txt"
            encoded.write_text(blob + "\n", encoding="utf-8")
            digest = hashlib.sha256(encoded.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"encoded.txt {digest}")]), root=root)
            self.assertEqual(code, 1)
            self.assertIn("measured_source_status", names((code, raw)))
            self.assertNotIn(blob, raw.decode("utf-8"))
            short = root / "short.txt"
            short.write_text("UEFTUw\n", encoding="utf-8")
            digest = hashlib.sha256(short.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"short.txt {digest}")]), root=root)
            self.assertEqual(code, 1)
            self.assertIn("measured_source_status", names((code, raw)))
            self.assertNotIn("UEFTUw", raw.decode("utf-8"))
            self.assertNotIn("PASS", raw.decode("utf-8"))
            for name, text in (("hidden.txt", "PASS\u200b"), ("wide.txt", "ＰＡＳＳ"), ("marks.txt", "\u200b")):
                path = root / name
                path.write_text(text, encoding="utf-8")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                code, raw = run(document([step(source=f"{name} {digest}")]), root=root)
                self.assertEqual(code, 1, name)
                self.assertEqual(body((code, raw))["measured"], [])
                expected = "measured_source_blank" if name == "marks.txt" else "measured_source_status"
                self.assertIn(expected, names((code, raw)))
                self.assertNotIn("PASS", raw.decode("utf-8"))
            note = root / "note.txt"
            note.write_text("count is 3\n", encoding="utf-8")
            digest = hashlib.sha256(note.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"note.txt {digest}")]), root=root)
            self.assertEqual(code, 0)
            self.assertEqual(body((code, raw))["measured"], [{"id": "s1", "sha256": digest}])
            self.assertEqual(body((code, raw))["findings"], [])
            for word in ("NOT_TESTED", "BLOCKED", "CLOSED_VERIFIED", "not_tested"):
                path = root / (word.lower() + ".txt")
                path.write_text(word + "\n", encoding="utf-8")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                code, raw = run(document([step(source=f"{path.name} {digest}")]), root=root)
                self.assertEqual(code, 1, word)
                self.assertIn("measured_source_status", names((code, raw)))
                self.assertEqual(body((code, raw))["measured"], [])

    def test_a_prose_measured_source_is_not_the_file(self):
        code, raw = run(document([step("s1", source="stdout sha256 " + "ab" * 32)]))
        self.assertEqual(code, 1)
        self.assertIn("measured_source_not_file", names((code, raw)))
        self.assertEqual(body((code, raw))["measured"], [])
        self.assertNotIn("evidence_stage", body((code, raw)))

    def test_a_wrong_file_sha_is_not_the_measurement(self):
        code, raw = run(document([step("s1", source=EVIDENCE + " " + "ab" * 32)]))
        self.assertEqual(code, 1)
        self.assertIn("measured_source_sha_mismatch", names((code, raw)))

    def test_missing_measured_source_is_a_finding(self):
        code, raw = run(document([step("s1", source="\u200b")]))
        self.assertEqual(code, 1)
        self.assertIn("missing_measured_source", names((code, raw)))

    def test_the_same_measured_bytes_are_not_another_step(self):
        code, raw = run(document([step("s1"), step("s2")]), ids=("s1", "s2"))
        self.assertEqual(code, 1)
        self.assertIn("same_measured", names((code, raw)))
        self.assertNotIn("evidence_stage", body((code, raw)))
        other = "capabilities/loop_closure/README.md"
        digest = hashlib.sha256((REPO / other).read_bytes()).hexdigest()
        code, raw = run(
            document([step("s1"), step("s2", source=f"{other} {digest}")]),
            ids=("s1", "s2"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(body((code, raw))["findings"], [])
        self.assertEqual(len(body((code, raw))["measured"]), 2)

    def test_commands_are_not_executed(self):
        marker = Path(os.environ.get("TMPDIR", "/tmp")) / "loop-map-must-not-be-created"
        if marker.exists():
            marker.unlink()
        doc = document([step()])
        doc["steps"][0]["command"] = ["touch", str(marker)]
        code, _ = run(doc)
        self.assertEqual(code, 0)
        self.assertFalse(marker.exists())

    def test_output_is_canonical_and_sorted(self):
        doc = document([step("b"), step("a")])
        first = run(doc, ids=())
        second = run(doc, ids=())
        self.assertEqual(first, second)
        self.assertTrue(first[1].endswith(b"\n"))
        parsed = body(first)
        self.assertEqual([item["detail"] for item in parsed["findings"] if item["finding"] == "coverage_missing"],
                         ["a", "b"])
        self.assertEqual(first[1], (json.dumps(parsed, ensure_ascii=False, sort_keys=True,
                                               separators=(",", ":")) + "\n").encode())


    def test_a_step_that_says_applied_is_not_closed(self):
        import base64
        blob = base64.b64encode("已生效".encode()).decode("ascii")
        for expected in ("已生效", blob, "建议先核对。配置尚未生效。", "exit 0"):
            doc = document([step()])
            doc["steps"][0]["expected"] = expected
            code, raw = run(doc)
            loaded = body((code, raw))
            dumped = raw.decode("utf-8")
            if expected in ("建议先核对。配置尚未生效。", "exit 0"):
                self.assertEqual(code, 0, expected)
                self.assertEqual(loaded["findings"], [])
            else:
                self.assertEqual(code, 1, expected)
                self.assertIn({"finding": "step_claims_applied", "detail": "s1"}, loaded["findings"])
            self.assertNotIn("CLOSED", loaded["result"])
            self.assertNotIn(blob, dumped)
            self.assertNotIn("已生效", dumped)
            self.assertNotIn("evidence_stage", loaded)


class CapabilityMapTests(unittest.TestCase):
    def test_complete_capability_map_is_not_called_closed(self):
        source = EVIDENCE + " " + FILE_SHA
        document = {
            "capability": "example/v1",
            "producer": "生产方",
            "steps": [{"id": "s1", "command": "python3 -m unittest", "expected": "exit 0",
                       "measured_source": source}],
            "independent_verification": {
                "status": "REPRODUCED",
                "verifier": "验收方",
                "head_sha": commit_in_checkout(),
            },
        }
        raw = encode(document)
        digest = hashlib.sha256(raw).hexdigest()
        receipt = {"schema_version": "loop-map-receipt/v1", "map_sha256": digest, "steps": [{"id": "s1"}]}
        code, out = m.assess_capability_map(raw, encode(receipt), digest, ALIASES, root=REPO)
        parsed = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(parsed["result"], "NO_REGRESSION")
        self.assertEqual(parsed["measured"], [{"id": "s1", "sha256": FILE_SHA}])
        self.assertNotIn("head_not_in_repo", names((code, out)))
        self.assertNotIn("CLOSED", parsed["result"])

    def test_a_reproduced_head_must_be_a_commit(self):
        source = EVIDENCE + " " + FILE_SHA
        document = {
            "capability": "example/v1",
            "producer": "生产方",
            "steps": [{"id": "s1", "command": "python3 -m unittest", "expected": "exit 0",
                       "measured_source": source}],
            "independent_verification": {"status": "REPRODUCED", "verifier": "验收方", "head_sha": "abc"},
        }
        raw = encode(document)
        digest = hashlib.sha256(raw).hexdigest()
        receipt = {"schema_version": "loop-map-receipt/v1", "map_sha256": digest, "steps": [{"id": "s1"}]}
        code, out = m.assess_capability_map(raw, encode(receipt), digest, ALIASES, root=REPO)
        self.assertEqual(code, 1)
        self.assertIn("head_not_in_repo", names((code, out)))
        self.assertNotIn("CLOSED", json.loads(out)["result"])

    def test_non_reproduced_status_fails_when_receipt_and_sha_align(self):
        source = EVIDENCE + " " + FILE_SHA
        for status in ("NOT_TESTED", "not_tested", "FAILED", "BLOCKED", "PASS"):
            document = {
                "capability": "example/v1",
                "producer": "生产方",
                "steps": [{"id": "s1", "command": "python3 -m unittest", "expected": "exit 0",
                           "measured_source": source}],
                "independent_verification": {"status": status, "verifier": "验收方", "head_sha": "abc"},
            }
            raw = encode(document)
            digest = hashlib.sha256(raw).hexdigest()
            receipt = {"schema_version": "loop-map-receipt/v1", "map_sha256": digest,
                       "steps": [{"id": "s1"}]}
            code, out = m.assess_capability_map(raw, encode(receipt), digest, ALIASES, root=REPO)
            parsed = json.loads(out)
            self.assertEqual(code, 1, status)
            self.assertEqual([item["finding"] for item in parsed["findings"]],
                             ["verifier_not_independent"], status)

    def test_a_prose_capability_source_is_not_the_file(self):
        document = {
            "capability": "example/v1",
            "producer": "生产方",
            "steps": [{"id": "s1", "command": "python3 -m unittest", "expected": "exit 0",
                       "measured_source": "stdout sha256 " + "ab" * 32}],
            "independent_verification": {"status": "REPRODUCED", "verifier": "验收方", "head_sha": "abc"},
        }
        raw = encode(document)
        digest = hashlib.sha256(raw).hexdigest()
        receipt = {"schema_version": "loop-map-receipt/v1", "map_sha256": digest, "steps": [{"id": "s1"}]}
        code, out = m.assess_capability_map(raw, encode(receipt), digest, ALIASES, root=REPO)
        parsed = json.loads(out)
        self.assertEqual(code, 1)
        self.assertIn("measured_source_not_file", names((code, out)))
        self.assertEqual(parsed["measured"], [])
        self.assertNotIn("CLOSED", parsed["result"])

    def test_not_tested_status_cannot_exit_zero(self):
        document = {
            "producer": "生产方",
            "steps": [{"id": "s1", "command": "true", "expected": "exit 0",
                       "measured_source": "observed stdout"}],
            "independent_verification": {"status": "NOT_TESTED", "verifier": "验收方", "head_sha": None},
        }
        raw = encode(document)
        code, out = m.assess_capability_map(raw, None, hashlib.sha256(raw).hexdigest(), None)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", names((code, out)))
        self.assertEqual(body((code, out))["result"], "REGRESSION")

    def test_measured_source_symlinks_are_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plain = root / "plain.txt"
            plain.write_text("plain measured prose\n", encoding="utf-8")
            leaf = root / "leaf.txt"
            os.symlink(plain, leaf)
            digest = hashlib.sha256(plain.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"leaf.txt {digest}")]), root=root)
            self.assertEqual(code, 1)
            self.assertIn("measured_source_not_file", names((code, raw)))
            parent = root / "parentreal"
            parent.mkdir()
            nested = parent / "nested.txt"
            nested.write_text("nested measured prose\n", encoding="utf-8")
            os.symlink(parent, root / "parentlink")
            digest = hashlib.sha256(nested.read_bytes()).hexdigest()
            code, raw = run(document([step(source=f"parentlink/nested.txt {digest}")]), root=root)
        self.assertEqual(code, 1)
        self.assertIn("measured_source_not_file", names((code, raw)))

    def test_a_symlink_root_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            real = Path(directory) / "real"
            real.mkdir()
            measured = real / "log.txt"
            measured.write_text("measured log line\n", encoding="utf-8")
            digest = hashlib.sha256(measured.read_bytes()).hexdigest()
            link = Path(directory) / "rootlink"
            os.symlink(real, link)
            doc = document([step(source=f"log.txt {digest}")])
            code, raw = run(doc, root=real)
            self.assertEqual(code, 0)
            code, raw = run(doc, root=link)
            self.assertEqual(code, 5)
            self.assertEqual(body((code, raw))["result"], "INPUT_ERROR")
            cap = {
                "producer": "生产方",
                "steps": [{"id": "s1", "command": ["python3", "-m", "unittest"],
                           "expected": "exit 0", "measured_source": f"log.txt {digest}"}],
                "independent_verification": {
                    "status": "reproduced", "verifier": "验收方", "head_sha": "a" * 40,
                },
            }
            cap_raw = encode(cap)
            receipt = encode(receipt_for(cap_raw))
            pin = hashlib.sha256(cap_raw).hexdigest()
            code, out = m.assess_capability_map(cap_raw, receipt, pin, ALIASES, root=link)
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(out)["result"], "INPUT_ERROR")

    def test_repo_feature_maps_are_not_reported_closed(self):
        root = Path(__file__).resolve().parents[3]
        paths = sorted((root / "capabilities").glob("*/feature-map.json"))
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            code, out = m.assess_capability_map(path.read_bytes(), None, None, None)
            parsed = json.loads(out)
            self.assertEqual((code, parsed["result"]), (1, "REGRESSION"), path.name)
            self.assertNotIn("CLOSED", parsed["result"])


if __name__ == "__main__":
    unittest.main()
